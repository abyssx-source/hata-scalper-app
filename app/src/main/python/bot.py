"""
Bot dagangan Hata - v1.4 MOD PAPER (berbilang syiling dan strategi serentak)
- Ambil harga live BTC/MYR dari Hata (REST setiap beberapa saat + WebSocket)
- Jalankan beberapa strategi serentak, setiap satu dengan akaun paper sendiri
- Papan pemuka dalam browser: http://127.0.0.1:8765
- Simpan candle dan trade ke folder data/

Versi ini TIDAK menghantar sebarang order ke Hata dan TIDAK mengandungi
sebarang fungsi withdraw/wallet.

Cara guna:
  python bot.py              -> jalankan bot (mod paper)
  python bot.py --semak      -> uji sambungan ke Hata, kemudian keluar
  python bot.py --simulasi   -> uji logik bot dengan harga rekaan (luar talian)
"""
import asyncio, collections, csv, datetime as dt, io, json, math, os, pkgutil, random, sys, threading, time, webbrowser, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config as C

try:
    import requests
except ImportError:
    requests = None
try:
    import websockets
except ImportError:
    websockets = None

MYT = dt.timezone(dt.timedelta(hours=8))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SIM = "--simulasi" in sys.argv
DATA = os.environ.get("HATA_DATA_DIR") or os.path.join(BASE_DIR, "data_simulasi" if SIM else "data")
os.makedirs(DATA, exist_ok=True)

LABELS = {"rsi": "RSI terlebih jual", "ma": "Silang purata (MA)", "breakout": "Breakout", "limit": "Harga had"}

_sim_clock = [None]
RUN = {"paused": False, "restart": False}
UI_API = "HATA-UI-API:6"          # papan pemuka mesti mempunyai penanda ini

# Syiling patuh Syariah (senarai SC) yang ada pasangan MYR di Hata
SHARIAH = ["BTCMYR", "ETHMYR", "SOLMYR", "XRPMYR", "ADAMYR", "XLMMYR", "LTCMYR", "BCHMYR",
           "LINKMYR", "AVAXMYR", "UNIMYR", "DOTMYR", "ATOMMYR", "WLDMYR"]

# Tetapan yang boleh diubah dari papan pemuka: jenis, min, maks
EDITABLE = {
    "TP_PCT": (float, 0.1, 50), "SL_PCT": (float, 0.1, 50), "MAX_HOLD_MIN": (int, 0, 10080),
    "TRADE_SIZE_RM": (float, 10, 50000), "PAPER_START_RM": (float, 10, 1000000),
    "FEE_PCT": (float, 0, 2), "SLIP_PCT": (float, 0, 2),
    "MAX_TRADES_PER_DAY": (int, 1, 200), "MAX_DAILY_LOSS_RM": (float, 1, 1000000),
    "RSI_LEVEL": (int, 5, 50), "MA_FAST": (int, 2, 100), "MA_SLOW": (int, 3, 300), "BREAKOUT_N": (int, 2, 300),
    "POLL_SECONDS": (int, 3, 120), "TIMEFRAME": (int, 1, 240),
    "PAIRS": (list, None, None), "STRATEGIES": (list, None, None),
    "ORDER_MODE": (str, ("taker", "maker"), None), "MAKER_WAIT_MIN": (int, 1, 240), "BOOK_PRICING": (bool, None, None),
}
TRADE_COLS = ["masuk", "keluar", "harga_masuk", "harga_keluar", "kuantiti", "kos_rm", "hasil_rm",
              "untung_rugi_rm", "sebab_masuk", "sebab_keluar", "sah", "mod", "spread_pct"]
TRADE_DEFAULTS = {"sah": "ya", "mod": "taker", "spread_pct": ""}
RESTART_KEYS = {"PAIRS", "STRATEGIES", "TIMEFRAME"}
SETTINGS_FILE = os.path.join(DATA, "settings.json")


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            for k, v in json.load(f).items():
                if k in EDITABLE:
                    setattr(C, k, v)
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"settings.json tidak sah, diabaikan: {e}")


def current_settings():
    return {k: getattr(C, k, None) for k in EDITABLE}


# ------------------------------------------------------------------ Order book (harga sebenar untuk paper)
def get_book(pair):
    r = requests.get(f"{C.API_BASE}/orderbook/api/orderbook", params={"pair_name": pair}, timeout=6)
    r.raise_for_status()
    d = (r.json() or {}).get("data") or {}
    asks = sorted((float(x["price"]), float(x["qty"])) for x in (d.get("asks") or []))
    bids = sorted(((float(x["price"]), float(x["qty"])) for x in (d.get("bids") or [])), reverse=True)
    return asks, bids


def walk_buy(asks, rm_amount):
    """Purata harga bila membeli RM tertentu dengan 'memakan' senarai ask."""
    spent = qty = 0.0
    for p, q in asks:
        take = min(q, (rm_amount - spent) / p)
        spent += take * p; qty += take
        if spent >= rm_amount - 1e-9:
            return spent / qty, True
    return (spent / qty if qty else None), False


def walk_sell(bids, qty_amount):
    got = sold = 0.0
    for p, q in bids:
        take = min(q, qty_amount - sold)
        got += take * p; sold += take
        if sold >= qty_amount - 1e-12:
            return got / sold, True
    return (got / sold if sold else None), False


def book_price(pair, side, rm_amount=None, qty=None):
    """Pulangkan (harga, spread_pct) dari order book, atau (None, None) jika gagal."""
    if SIM or not getattr(C, "BOOK_PRICING", True) or not requests:
        return None, None
    try:
        asks, bids = get_book(pair)
        if not asks or not bids:
            return None, None
        spread = (asks[0][0] - bids[0][0]) / ((asks[0][0] + bids[0][0]) / 2) * 100
        if side == "buy":
            px, full = walk_buy(asks, rm_amount)
        else:
            px, full = walk_sell(bids, qty)
        if px and not full:   # buku terlalu nipis: anggap baki dipenuhi 1% lebih teruk
            px = px * (1.01 if side == "buy" else 0.99)
        return px, spread
    except Exception as e:
        log(f"{pair}: order book gagal ({e}), guna harga terakhir")
        return None, None


def apply_settings(new):
    """Sahkan, simpan dan guna tetapan. Pulangkan (ralat, perlu_mula_semula)."""
    clean = {}
    for k, v in new.items():
        if k not in EDITABLE:
            continue
        typ, lo, hi = EDITABLE[k]
        try:
            if typ is bool:
                v = v in (True, 1, "1", "true", "ya", "on")
            elif typ is str:
                v = str(v).strip().lower()
                if v not in lo:
                    return f"Nilai {k} tidak sah.", False
            elif typ is list:
                v = [str(x).strip().upper() if k == "PAIRS" else str(x).strip().lower() for x in v]
                if k == "PAIRS":
                    v = [x for x in v if x in SHARIAH]
                if k == "STRATEGIES":
                    v = [x for x in v if x in LABELS]
                if not v:
                    return f"Pilih sekurang-kurangnya satu untuk {k}.", False
            else:
                v = typ(v)
                if not (lo <= v <= hi):
                    return f"{k} mesti antara {lo} dan {hi}.", False
        except Exception:
            return f"Nilai {k} tidak sah.", False
        clean[k] = v
    if "TIMEFRAME" in clean and clean["TIMEFRAME"] not in (1, 5, 15, 30, 60, 240):
        return "Saiz candle mesti 1, 5, 15, 30, 60 atau 240 minit.", False
    fast, slow = clean.get("MA_FAST", C.MA_FAST), clean.get("MA_SLOW", C.MA_SLOW)
    if fast >= slow:
        return "MA pantas mesti lebih kecil daripada MA perlahan.", False
    def _same(a, b):
        return sorted(a) == sorted(b) if isinstance(a, list) and isinstance(b, list) else a == b
    restart = any(k in RESTART_KEYS and not _same(clean[k], getattr(C, k, None)) for k in clean)
    saved = {}
    try:
        with open(SETTINGS_FILE) as f:
            saved = json.load(f)
    except Exception:
        pass
    saved.update(clean)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(saved, f, indent=1)
    for k, v in clean.items():
        setattr(C, k, v)
    return None, restart
EVENTS = collections.deque(maxlen=80)
UI_CMDS = []
UI_LOCK = threading.Lock()


def now():
    if _sim_clock[0] is not None:
        return dt.datetime.fromtimestamp(_sim_clock[0], MYT)
    return dt.datetime.now(MYT)


def tstr(t):
    return dt.datetime.fromtimestamp(t, MYT).strftime("%Y-%m-%d %H:%M")


def rm(v):
    return f"{'-' if v < 0 else ''}RM{abs(v):,.2f}"


def fp(v):
    """Format harga ikut saiznya (BTC 195,062.00 / XRP 3.2800 / ADA 0.5440)."""
    a = abs(v)
    return f"{v:,.2f}" if a >= 100 else f"{v:,.3f}" if a >= 10 else f"{v:,.4f}" if a >= 0.1 else f"{v:,.6f}"


def pairs():
    out = []
    for p in getattr(C, "PAIRS", [getattr(C, "PAIR", "BTCMYR")]):
        p = p.strip().upper()
        if p and p not in out:
            out.append(p)
    return out or ["BTCMYR"]


def log(msg):
    print(f"[{now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


_STRATS = []


def strategies():
    if _STRATS:
        return list(_STRATS)
    out = _STRATS
    for s in getattr(C, "STRATEGIES", [getattr(C, "STRATEGY", "rsi")]):
        s = s.strip().lower()
        if s not in LABELS:
            log(f"Strategi '{s}' tidak dikenali, diabaikan.")
        elif s == "limit" and not C.LIMIT_PRICE:
            log("Strategi 'limit' diabaikan kerana LIMIT_PRICE = 0.")
        elif s not in out:
            out.append(s)
    return out or ["rsi"]


# ------------------------------------------------------------------ Notifikasi
class Telegram:
    def __init__(self):
        self.on = bool(C.TELEGRAM_TOKEN and C.TELEGRAM_CHAT_ID and requests and not SIM)
        self.offset = 0
        self.url = f"https://api.telegram.org/bot{C.TELEGRAM_TOKEN}"

    def send(self, text, strat=None):
        log("NOTIFIKASI: " + text.replace("\n", " | "))
        EVENTS.appendleft({"t": now().strftime("%d/%m %H:%M:%S"), "msg": text, "s": strat})
        if not self.on:
            return
        try:
            requests.post(f"{self.url}/sendMessage",
                          json={"chat_id": C.TELEGRAM_CHAT_ID, "text": text}, timeout=10)
        except Exception as e:
            log(f"Telegram gagal: {e}")

    def commands(self):
        if not self.on:
            return []
        try:
            r = requests.get(f"{self.url}/getUpdates",
                             params={"offset": self.offset, "timeout": 0}, timeout=10).json()
        except Exception:
            return []
        out = []
        for u in r.get("result", []):
            self.offset = u["update_id"] + 1
            m = u.get("message") or {}
            if str(m.get("chat", {}).get("id")) == str(C.TELEGRAM_CHAT_ID):
                out.append((m.get("text") or "").strip().lower())
        return out


# ------------------------------------------------------------------ Strategi
def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    g = l = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        g += max(d, 0); l += max(-d, 0)
    g /= n; l /= n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        g = (g * (n - 1) + max(d, 0)) / n
        l = (l * (n - 1) + max(-d, 0)) / n
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)


def sma(v, n):
    return sum(v[-n:]) / n if len(v) >= n else None


def need(strat):
    return {"rsi": 15, "ma": C.MA_SLOW + 1, "breakout": C.BREAKOUT_N + 1}.get(strat, 0)


def entry_signal(strat, candles):
    """Dipanggil setiap kali candle tutup. Pulangkan sebab (teks) jika patut beli."""
    c = [x["c"] for x in candles[-500:]]
    if strat == "rsi":
        r1, r2 = rsi(c[:-1]), rsi(c)
        if r1 is not None and r2 is not None and r1 >= C.RSI_LEVEL > r2:
            return f"RSI jatuh bawah {C.RSI_LEVEL} ({r2:.1f})"
    elif strat == "ma":
        if len(c) >= C.MA_SLOW + 1:
            f1, s1 = sma(c[:-1], C.MA_FAST), sma(c[:-1], C.MA_SLOW)
            f2, s2 = sma(c, C.MA_FAST), sma(c, C.MA_SLOW)
            if f1 <= s1 and f2 > s2:
                return f"MA{C.MA_FAST} silang atas MA{C.MA_SLOW}"
    elif strat == "breakout":
        if len(candles) > C.BREAKOUT_N:
            hi = max(x["h"] for x in candles[-C.BREAKOUT_N - 1:-1])
            if c[-1] > hi:
                return f"Breakout melepasi {fp(hi)}"
    return None


def indicator_text(strat, candles):
    c = [x["c"] for x in candles[-500:]]
    if strat == "rsi":
        r = rsi(c)
        return f"RSI {r:.1f} · beli bila jatuh bawah {C.RSI_LEVEL}" if r is not None else None
    if strat == "ma":
        f, s = sma(c, C.MA_FAST), sma(c, C.MA_SLOW)
        if not s:
            return None
        return f"MA{C.MA_FAST} {'atas' if f > s else 'bawah'} MA{C.MA_SLOW} · beli bila silang ke atas"
    if strat == "breakout" and len(candles) > C.BREAKOUT_N:
        return f"Beli bila tutup atas {fp(max(x['h'] for x in candles[-C.BREAKOUT_N - 1:-1]))}"
    if strat == "limit":
        return f"Beli bila harga ≤ {fp(C.LIMIT_PRICE)}"
    return None


# ------------------------------------------------------------------ Akaun paper (satu setiap strategi)
class Engine:
    def __init__(self, strat, hub, tg):
        self.strat, self.hub, self.tg = strat, hub, tg
        self.coin = hub.pair.replace("MYR", "")
        self.tag = f"[PAPER · {self.coin} · {LABELS[strat]}]"
        self.trade_file = os.path.join(DATA, f"trades_paper_{hub.pair}_{strat}.csv")
        self.state_file = os.path.join(DATA, f"state_paper_{hub.pair}_{strat}.json")
        self._migrate_old()
        self._migrate_csv()
        self.st = self._load_state()

    def _migrate_csv(self):
        """Pastikan fail trade lama mempunyai semua lajur terkini."""
        if not os.path.exists(self.trade_file):
            return
        with open(self.trade_file, newline="") as f:
            rows = list(csv.DictReader(f))
            f.seek(0)
            head = next(csv.reader(f), [])
        if head == TRADE_COLS:
            return
        head = ["kuantiti" if h == "kuantiti_btc" else h for h in head]
        with open(self.trade_file, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(TRADE_COLS)
            for r in rows:
                r = {("kuantiti" if k == "kuantiti_btc" else k): v for k, v in r.items()}
                w.writerow([r.get(c) or TRADE_DEFAULTS.get(c, "") for c in TRADE_COLS])

    def _migrate_old(self):
        """Fail versi lama (BTC sahaja) dipindahkan ke nama baharu."""
        if self.hub.pair != "BTCMYR":
            return
        olds = [(f"trades_paper_{self.strat}.csv", self.trade_file), (f"state_paper_{self.strat}.json", self.state_file)]
        if self.strat == "rsi":
            olds += [("trades_paper.csv", self.trade_file), ("state_paper.json", self.state_file)]
        for old, new in olds:
            old = os.path.join(DATA, old)
            if os.path.exists(old) and not os.path.exists(new):
                os.replace(old, new)

    def _load_state(self):
        try:
            with open(self.state_file) as f:
                return json.load(f)
        except Exception:
            return {"cash": C.PAPER_START_RM, "pos": None, "day": "", "day_pnl": 0.0,
                    "day_trades": 0, "total_pnl": 0.0, "n": 0, "wins": 0, "stop_notified": False}

    def _save_state(self):
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.st, f, indent=1)
        os.replace(tmp, self.state_file)

    def _append_trade(self, row):
        new = not os.path.exists(self.trade_file)
        with open(self.trade_file, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(TRADE_COLS)
            w.writerow(list(row) + [""] * (len(TRADE_COLS) - len(row)))

    def send(self, text):
        self.tg.send(f"{self.tag} {text}", self.strat)

    def roll_day(self):
        d = now().strftime("%Y-%m-%d")
        if self.st["day"] != d:
            if self.st["day"]:
                self.send(f"Ringkasan {self.st['day']}: {self.st['day_trades']} trade, "
                          f"untung/rugi {rm(self.st['day_pnl'])}. Tunai {rm(self.st['cash'])}.")
            self.st.update(day=d, day_pnl=0.0, day_trades=0, stop_notified=False)
            self._save_state()

    def can_enter(self):
        s = self.st
        if RUN["paused"] or s["pos"] or s.get("pending"):
            return False
        if s["day_trades"] >= C.MAX_TRADES_PER_DAY:
            return False
        if s["day_pnl"] <= -abs(C.MAX_DAILY_LOSS_RM):
            if not s["stop_notified"]:
                s["stop_notified"] = True; self._save_state()
                self.send(f"BREK: rugi hari ini {rm(s['day_pnl'])} mencapai had. Berhenti beli hingga esok.")
            return False
        return s["cash"] >= 10

    def signal_buy(self, price, why):
        """Isyarat beli: taker beli serta-merta; maker letak order limit maya dan tunggu."""
        if getattr(C, "ORDER_MODE", "taker") == "maker":
            bp, spread = book_price(self.hub.pair, "sell", qty=1e-12)       # harga bid terbaik
            limit = min(price, bp) if bp else price * 0.999
            self.st["pending"] = {"limit": limit, "t": int(now().timestamp()), "why": why, "spread": spread}
            self._save_state()
            self.send(f"ORDER MAKER @ {fp(limit)} (menunggu {C.MAKER_WAIT_MIN} minit)\nSebab: {why}")
        else:
            self.buy(price, why)

    def check_pending(self, price):
        pd = self.st.get("pending")
        if not pd:
            return
        if price <= pd["limit"]:
            self.st["pending"] = None
            self.buy(pd["limit"], pd["why"], maker=True, spread=pd.get("spread"))
        elif now().timestamp() - pd["t"] > C.MAKER_WAIT_MIN * 60:
            self.st["pending"] = None
            self.st["missed"] = self.st.get("missed", 0) + 1
            self._save_state()
            self.send(f"Order maker @ {fp(pd['limit'])} tidak dipenuhi dalam {C.MAKER_WAIT_MIN} minit, dibatalkan.")

    def buy(self, price, why, maker=False, spread=None):
        s = self.st
        size = min(C.TRADE_SIZE_RM, s["cash"])
        if size < 10:
            return
        if maker:
            fill, fee = price, 0.0
        else:
            bp, spread = book_price(self.hub.pair, "buy", rm_amount=size)
            fill = bp if bp else price * (1 + C.SLIP_PCT / 100)
            fee = size * C.FEE_PCT / 100
        qty = (size - fee) / fill
        s["cash"] -= size
        s["pos"] = {"qty": qty, "entry": fill, "cost": size, "t": int(now().timestamp()),
                    "tp": fill * (1 + C.TP_PCT / 100), "sl": fill * (1 - C.SL_PCT / 100), "why": why,
                    "mode": "maker" if maker else "taker", "spread": spread}
        s["day_trades"] += 1
        self._save_state()
        p = s["pos"]
        self.send(f"BELI {rm(size)} @ {fp(fill)} ({'maker, yuran 0%' if maker else 'taker'})\nSebab: {why}\nTP {fp(p['tp'])} | SL {fp(p['sl'])}")

    def sell(self, price, why, maker=False):
        s = self.st; p = s["pos"]
        if not p:
            return
        if maker:                       # take profit sebagai order limit maker: yuran 0%
            fill, fee_pct = price, 0.0
        else:
            bp, _ = book_price(self.hub.pair, "sell", qty=p["qty"])
            fill = bp if bp else price * (1 - C.SLIP_PCT / 100)
            fee_pct = C.FEE_PCT
        gross = p["qty"] * fill
        net = gross - gross * fee_pct / 100
        pnl = net - p["cost"]
        s["cash"] += net; s["pos"] = None
        s["day_pnl"] += pnl; s["total_pnl"] += pnl; s["n"] += 1; s["wins"] += pnl > 0
        self._save_state()
        self._append_trade([tstr(p["t"]), now().strftime("%Y-%m-%d %H:%M"), float(f"{p['entry']:.6g}"), float(f"{fill:.6g}"),
                            f"{p['qty']:.8f}", round(p["cost"], 2), round(net, 2), round(pnl, 2), p["why"], why,
                            "tidak" if p.get("gap") else "ya", p.get("mode", "taker"),
                            "" if p.get("spread") is None else round(p["spread"], 3)])
        wr = s["wins"] / s["n"] * 100
        if p.get("gap"):
            why += " (terjejas jurang)"
        self.send(f"JUAL @ {fp(fill)} ({why})\nUntung/rugi: {rm(pnl)}\n"
                  f"Hari ini {rm(s['day_pnl'])} | Jumlah {rm(s['total_pnl'])} | Win rate {wr:.0f}% ({s['n']} trade)")

    def on_price(self, price):
        self.roll_day()
        self.check_pending(price)
        p = self.st["pos"]
        if p:
            if price <= p["sl"]:
                self.sell(price, "Cut loss")
            elif price >= p["tp"]:
                if p.get("mode") == "maker":
                    self.sell(p["tp"], "Take profit", maker=True)
                else:
                    self.sell(price, "Take profit")
            elif C.MAX_HOLD_MIN and now().timestamp() - p["t"] >= C.MAX_HOLD_MIN * 60:
                self.sell(price, "Masa tamat")
        elif self.strat == "limit" and price <= C.LIMIT_PRICE and self.can_enter():
            self.buy(price, f"Harga sampai paras had {fp(C.LIMIT_PRICE)}")

    def on_candle_close(self, candles):
        if self.strat != "limit" and self.can_enter():
            why = entry_signal(self.strat, candles)
            if why:
                self.signal_buy(candles[-1]["c"], why)


# ------------------------------------------------------------------ Hab harga (dikongsi semua strategi)
class Hub:
    def __init__(self, pair, tg):
        self.pair, self.tg = pair, tg
        self.candle_file = os.path.join(DATA, f"candles_{pair}_{C.TIMEFRAME}m.csv")
        self.change = None
        self.candles = self._load_candles()
        self.last_seen = (self.candles[-1]["t"] + C.TIMEFRAME * 60) if self.candles else None
        self.cur = None
        self.last_price = None
        self.updated = 0
        self.engines = [Engine(s, self, tg) for s in strategies()]

    def _load_candles(self):
        out = []
        if os.path.exists(self.candle_file):
            with open(self.candle_file) as f:
                for r in csv.DictReader(f):
                    try:
                        out.append({"t": int(r["timestamp"]), "o": float(r["open"]), "h": float(r["high"]),
                                    "l": float(r["low"]), "c": float(r["close"]), "v": float(r.get("volume") or 0)})
                    except Exception:
                        pass
        if out:
            log(f"{self.pair}: {len(out)} candle lama dimuatkan.")
        return out[-1000:]

    def _append_candle(self, k):
        new = not os.path.exists(self.candle_file)
        with open(self.candle_file, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "timestamp", "open", "high", "low", "close", "volume"])
            w.writerow([tstr(k["t"]), k["t"], k["o"], k["h"], k["l"], k["c"], k.get("v", 0)])

    def on_price(self, price):
        self.last_price = price
        self.updated = time.time()
        for e in self.engines:
            e.on_price(price)

    def on_candle_close(self, k):
        self.candles.append(k)
        self.candles = self.candles[-1000:]
        self._append_candle(k)
        if not SIM:
            info = " | ".join(f"{e.strat}: {indicator_text(e.strat, self.candles) or 'mengumpul data'}" for e in self.engines)
            log(f"{self.pair} candle {tstr(k['t'])} tutup @ {fp(k['c'])} | {info}")
        for e in self.engines:
            e.on_candle_close(self.candles)

    def _check_gap(self):
        t = _sim_clock[0] if _sim_clock[0] is not None else time.time()
        gap_limit = max(15 * 60, 3 * C.TIMEFRAME * 60)
        if self.last_seen and t - self.last_seen > gap_limit:
            hrs = (t - self.last_seen) / 3600
            self.candles, self.cur = [], None            # panaskan semula strategi dengan data baharu
            hit = 0
            for e in self.engines:
                if e.st.get("pending"):
                    e.st["pending"] = None; e._save_state()
                if e.st["pos"] and not e.st["pos"].get("gap"):
                    e.st["pos"]["gap"] = True; e._save_state(); hit += 1
            self.tg.send(f"{self.pair}: bot terhenti {hrs:.1f} jam. Strategi dipanaskan semula"
                         + (f"; {hit} posisi ditanda 'terjejas' dan tidak dikira dalam statistik." if hit else "."))
        self.last_seen = t

    def update_candle(self, k):
        self._check_gap()
        if self.cur and k["t"] > self.cur["t"]:
            self.on_candle_close(self.cur)
        if not self.cur or k["t"] >= self.cur["t"]:
            self.cur = k
        self.on_price(k["c"])

    def on_polled_price(self, price, ts=None):
        ts = ts or int(time.time())
        b = ts - ts % (C.TIMEFRAME * 60)
        if self.cur and self.cur["t"] == b:
            k = dict(self.cur, h=max(self.cur["h"], price), l=min(self.cur["l"], price), c=price)
        else:
            k = {"t": b, "o": price, "h": price, "l": price, "c": price, "v": 0}
        self.update_candle(k)

    def engine(self, strat):
        return next((e for e in self.engines if e.strat == strat), None)


class Fleet:
    """Semua syiling."""
    def __init__(self, tg):
        self.tg = tg
        self.hubs = {p: Hub(p, tg) for p in pairs()}
        self.ws_ok = False
        self.last_poll = 0
        self.net_fail = None       # masa sambungan mula gagal
        self.net_told = False
        self._import_seed()

    def _import_seed(self):
        """Import trade sah dari versi PC (sekali sahaja, dalam app baharu)."""
        flag = os.path.join(DATA, ".seed_done")
        if os.path.exists(flag):
            return
        try:
            text = pkgutil.get_data(__name__, "seed_trades.csv").decode("utf-8")
        except Exception:
            text = None
        open(flag, "w").close()
        if not text:
            return
        n = 0
        for r in csv.DictReader(text.splitlines()):
            e = self.engine(r["pair"], r["strategi"])
            if not e:
                continue
            pnl = float(r["untung_rugi_rm"])
            e._append_trade([r["masuk"], r["keluar"], r["harga_masuk"], r["harga_keluar"], r["kuantiti"],
                             r["kos_rm"], r["hasil_rm"], r["untung_rugi_rm"], r["sebab_masuk"], r["sebab_keluar"], "ya"])
            e.st["cash"] += pnl; e.st["total_pnl"] += pnl; e.st["n"] += 1; e.st["wins"] += pnl > 0
            e._save_state(); n += 1
        if n:
            self.tg.send(f"{n} trade paper sah dari PC telah diimport.")

    def engine(self, pair, strat):
        h = self.hubs.get(pair)
        return h.engine(strat) if h else None

    def handle(self, cmd):
        base, _, rest = cmd.partition("_")
        if base in ("/stop", "stop"):
            RUN["paused"] = True
            self.tg.send("Semua strategi DIJEDA: tiada belian baharu. Posisi terbuka masih dijaga TP/SL.")
        elif base in ("/mula", "mula", "/start"):
            RUN["paused"] = False
            self.tg.send("Semua strategi aktif semula.")
        elif base in ("/jual", "jual"):
            pair, _, strat = rest.upper().partition("_")
            targets = [self.engine(pair, strat.lower())] if rest else [e for h in self.hubs.values() for e in h.engines]
            sold = False
            for e in targets:
                if e and e.st["pos"] and e.hub.last_price:
                    e.sell(e.hub.last_price, "Jual manual"); sold = True
            if not sold:
                self.tg.send("Tiada posisi untuk dijual.")
        elif base in ("/status", "status"):
            lines = []
            for h in self.hubs.values():
                for e in h.engines:
                    s = e.st
                    lines.append(f"{e.coin} {LABELS[e.strat]}: {s['n']} trade, {rm(s['total_pnl'])}{' (posisi)' if s['pos'] else ''}")
            self.tg.send("\n".join(lines))
        elif cmd:
            self.tg.send("Arahan: /status /stop /mula /jual")


# ------------------------------------------------------------------ Sambungan Hata
def get_prices():
    """Satu panggilan untuk semua pasangan. Pulangkan {pair: (harga, perubahan_24j_%)}."""
    r = requests.get(f"{C.API_BASE}/orderbook/api/v2/exchange-info", timeout=10)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict):
        data = data.get("data", data.get("result", []))
    out = {}
    for x in data:
        p = x.get("txpair") or x.get("symbol") or f"{x.get('base')}{x.get('quote')}"
        try:
            out[p] = (float(x["price"]), float(x.get("percentage") or 0))
        except Exception:
            pass
    return out


def get_ws_token():
    r = requests.post(C.TOKEN_URL, timeout=10)
    r.raise_for_status()
    j = r.json()
    return (j.get("data") or {}).get("token") or j.get("token")


async def ws_feed(fleet, max_msgs=None):
    token = await asyncio.to_thread(get_ws_token)
    plist = list(fleet.hubs) if fleet else pairs()
    async with websockets.connect(C.WS_URL, ping_interval=None, open_timeout=15) as ws:
        await ws.send(json.dumps({"id": 1, "connect": {"token": token}}))
        for i, p in enumerate(plist):
            await ws.send(json.dumps({"id": 2 + i, "subscribe": {"channel": f"public:{p}@candles_{C.TIMEFRAME}"}}))
        log(f"WebSocket bersambung, langgan {len(plist)} syiling")
        n = 0
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=150)
            for line in str(raw).split("\n"):
                if not line.strip():
                    continue
                m = json.loads(line)
                if m == {}:
                    await ws.send("{}")          # balas ping
                    continue
                if "error" in m:
                    raise RuntimeError(f"Ralat WebSocket: {m['error']}")
                push = m.get("push") or {}
                d = ((push.get("pub") or {}).get("data") or {}).get("data")
                pair = str(push.get("channel", "")).split(":")[-1].split("@")[0]
                if max_msgs is not None:
                    print("  mesej:", line[:300])
                    n += 1
                    if n >= max_msgs:
                        return
                hub = fleet.hubs.get(pair) if fleet else None
                if hub and isinstance(d, dict) and "t" in d:
                    hub.update_candle({"t": int(d["t"]), "o": float(d["o"]), "h": float(d["h"]),
                                       "l": float(d["l"]), "c": float(d["c"]), "v": float(d.get("v") or 0)})


async def feed_loop(fleet):
    """REST sentiasa berjalan (harga tetap dikemas kini walaupun pasaran sunyi);
    WebSocket menambah kemas kini serta-merta bila ada transaksi."""
    async def ws_forever():
        while C.USE_WEBSOCKET and websockets:
            try:
                fleet.ws_ok = True
                await ws_feed(fleet)
            except Exception as e:
                fleet.ws_ok = False
                log(f"WebSocket terputus ({e}). Harga masih dikemas kini melalui REST. Cuba semula dalam 60 saat.")
            await asyncio.sleep(60)

    async def poll_forever():
        while True:
            try:
                prices = await asyncio.to_thread(get_prices)
                if fleet.net_fail and fleet.net_told:
                    fleet.tg.send(f"Sambungan ke Hata pulih selepas {(time.time() - fleet.net_fail) / 60:.0f} minit.")
                fleet.net_fail, fleet.net_told = None, False
                for p, h in fleet.hubs.items():
                    if p in prices:
                        h.change = prices[p][1]
                        h.on_polled_price(prices[p][0])
                    elif not h.last_price:
                        log(f"{p} tiada dalam senarai Hata. Semak ejaan dalam PAIRS.")
                fleet.last_poll = time.time()
            except Exception as e:
                log(f"Gagal dapat harga: {e}")
                fleet.net_fail = fleet.net_fail or time.time()
                if not fleet.net_told and time.time() - fleet.net_fail > 120:
                    fleet.net_told = True
                    fleet.tg.send("Tiada sambungan ke Hata sejak "
                                  f"{dt.datetime.fromtimestamp(fleet.net_fail, MYT):%H:%M}. Semak internet atau tetapan bateri.")
            await asyncio.sleep(C.POLL_SECONDS)

    await asyncio.gather(ws_forever(), poll_forever())


async def command_loop(fleet):
    while True:
        with UI_LOCK:
            cmds = UI_CMDS[:]; UI_CMDS.clear()
        cmds += await asyncio.to_thread(fleet.tg.commands)
        for cmd in cmds:
            fleet.handle(cmd)
        await asyncio.sleep(1)


# ------------------------------------------------------------------ Papan pemuka
def read_trades(path, limit=100):
    rows = []
    if os.path.exists(path):
        with open(path, newline="") as f:
            rows = list(csv.DictReader(f))
    return rows[-limit:]


def acct_summary(e, lp):
    s = e.st; p = s.get("pos")
    unreal = p["qty"] * lp * (1 - C.FEE_PCT / 100) - p["cost"] if (p and lp) else None
    return s, unreal


def trade_rows(e):
    out = []
    for r in read_trades(e.trade_file, 5000):
        try:
            out.append({"pair": e.hub.pair, "coin": e.coin, "key": e.strat, "masuk": r.get("masuk"),
                        "keluar": r.get("keluar"), "pnl": float(r.get("untung_rugi_rm") or 0),
                        "sah": (r.get("sah") or "ya") != "tidak", "why": r.get("sebab_keluar") or "",
                        "mod": r.get("mod") or "taker", "label": LABELS.get(e.strat, e.strat)})
        except Exception:
            pass
    return out


def stats(rows):
    v = [r for r in rows if r["sah"]]
    return {"n": len(v), "wins": sum(1 for r in v if r["pnl"] > 0), "pnl": round(sum(r["pnl"] for r in v), 2),
            "bad": len(rows) - len(v)}


def snapshot(fleet, pair=None, with_trades=False):
    hub = fleet.hubs.get(pair) or next(iter(fleet.hubs.values()))
    lp = hub.last_price
    ks = hub.candles[-300:] + ([hub.cur] if hub.cur else [])
    live = hub.candles + ([hub.cur] if hub.cur else [])
    strats = []
    for e in hub.engines:
        s, unreal = acct_summary(e, lp)
        strats.append({"key": e.strat, "label": LABELS[e.strat], "state": s, "unreal": unreal,
                       "need": need(e.strat), "indicator": indicator_text(e.strat, live),
                       "trades": read_trades(e.trade_file), "stat": stats(trade_rows(e))})
    coins, ranking, all_trades = [], [], []
    for p, h in fleet.hubs.items():
        cst = {"n": 0, "pnl": 0.0}
        for e in h.engines:
            rows = trade_rows(e)
            if with_trades:
                all_trades += rows
            st = stats(rows)
            cst["n"] += st["n"]; cst["pnl"] += st["pnl"]
            ranking.append({"pair": p, "coin": p.replace("MYR", ""), "key": e.strat, "label": LABELS[e.strat],
                            "pnl": st["pnl"], "n": st["n"], "wins": st["wins"], "open": bool(e.st["pos"])})
        if with_trades:
            for e in h.engines:
                ps = e.st.get("pos"); pd = e.st.get("pending")
                if ps:
                    _, ur = acct_summary(e, h.last_price)
                    all_trades.append({"pair": p, "coin": e.coin, "key": e.strat, "label": LABELS[e.strat], "open": True,
                                       "masuk": tstr(ps["t"]), "keluar": "", "pnl": ur or 0, "sah": not ps.get("gap"),
                                       "why": "Posisi terbuka", "mod": ps.get("mode", "taker")})
                elif pd:
                    all_trades.append({"pair": p, "coin": e.coin, "key": e.strat, "label": LABELS[e.strat], "open": True,
                                       "pending": True, "masuk": tstr(pd["t"]), "keluar": "", "pnl": 0, "sah": True,
                                       "why": f"Order maker @ {fp(pd['limit'])}", "mod": "maker"})
        coins.append({"pair": p, "coin": p.replace("MYR", ""), "price": h.last_price, "change": h.change,
                      "pnl": round(cst["pnl"], 2), "open": sum(1 for e in h.engines if e.st["pos"]), "n": cst["n"]})
    ranking.sort(key=lambda x: (-x["pnl"], -x["n"]))
    return {
        "pair": hub.pair, "coin": hub.pair.replace("MYR", ""), "tf": C.TIMEFRAME, "tp": C.TP_PCT, "sl": C.SL_PCT,
        "size": C.TRADE_SIZE_RM, "fee": C.FEE_PCT, "maxTrades": C.MAX_TRADES_PER_DAY,
        "maxLoss": C.MAX_DAILY_LOSS_RM, "start": C.PAPER_START_RM, "limit": C.LIMIT_PRICE,
        "params": {"rsiLevel": C.RSI_LEVEL, "maFast": C.MA_FAST, "maSlow": C.MA_SLOW, "breakoutN": C.BREAKOUT_N},
        "price": lp, "change": hub.change, "updated": hub.updated, "now": time.time(), "paused": RUN["paused"],
        "feed": ("WebSocket + REST" if fleet.ws_ok else "REST") + f" · semak setiap {C.POLL_SECONDS}s",
        "lastPoll": fleet.last_poll, "nextClose": (hub.cur["t"] + C.TIMEFRAME * 60) if hub.cur else None,
        "nCandles": len(hub.candles),
        "candles": [{"t": k["t"], "o": k["o"], "h": k["h"], "l": k["l"], "c": k["c"]} for k in ks],
        "strategies": strats, "coins": coins, "ranking": ranking, "events": list(EVENTS),
        "settings": current_settings(), "shariah": SHARIAH, "labels": LABELS,
        "net": {"ok": fleet.net_fail is None, "since": fleet.net_fail},
        "allTrades": all_trades if with_trades else None,
    }


_SRV = {"server": None, "fleet": None}


_PAGE = {"html": None, "t": 0}


def load_page():
    url = getattr(C, "DASHBOARD_URL", "")
    if url and requests and time.time() - _PAGE["t"] > 300:
        _PAGE["t"] = time.time()
        try:
            r = requests.get(url, timeout=6)
            if r.ok and UI_API in r.text:
                _PAGE["html"] = r.text
        except Exception:
            pass
    if _PAGE["html"]:
        return _PAGE["html"]
    try:
        with open(os.path.join(BASE_DIR, "dashboard.html"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return pkgutil.get_data(__name__, "dashboard.html").decode("utf-8")   # dalam app Android


def start_dashboard(fleet):
    _SRV["fleet"] = fleet
    if _SRV["server"]:          # sudah berjalan (bot dimulakan semula dalam proses sama)
        return

    pin = str(getattr(C, "DASHBOARD_PIN", "") or "")
    remote = bool(getattr(C, "ALLOW_REMOTE", False))

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _local(self):
            return self.client_address[0] in ("127.0.0.1", "::1")

        def _authed(self):
            if self._local():
                return True
            if not pin:
                return False
            cookies = dict(c.strip().partition("=")[::2] for c in self.headers.get("Cookie", "").split(";") if "=" in c)
            return cookies.get("hata_pin") == pin

        def _login_page(self, wrong=False):
            msg = "PIN salah. Cuba lagi." if wrong else "Masukkan PIN papan pemuka."
            if not pin:
                msg = "Akses jauh belum ditetapkan: isi DASHBOARD_PIN dalam config.py."
            page = ('<!DOCTYPE html><html lang="ms"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<title>Hata Scalper</title></head><body style="margin:0;background:#1b1c24;color:#eceaf6;font:16px system-ui;display:grid;place-items:center;height:100vh">'
                    '<form method="GET" action="/login" style="text-align:center"><h2 style="margin:0 0 8px">Hata Scalper</h2>'
                    f'<p style="color:#8d8ca3">{msg}</p>'
                    '<input name="pin" type="password" inputmode="numeric" autofocus style="font-size:22px;padding:12px 16px;border-radius:16px;border:0;background:#121319;color:#fff;text-align:center;width:200px">'
                    '<br><button style="margin-top:14px;font-size:16px;padding:12px 28px;border-radius:99px;border:0;background:#8f7dff;color:#fff">Masuk</button></form></body></html>')
            self._send(401, page, "text/html; charset=utf-8")

        def _send(self, code, body, ctype):
            b = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.startswith("/login"):
                q = self.path.partition("?")[2]
                given = dict(x.partition("=")[::2] for x in q.split("&") if x).get("pin", "")
                if pin and given == pin:
                    self.send_response(302)
                    self.send_header("Set-Cookie", f"hata_pin={pin}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict")
                    self.send_header("Location", "/")
                    self.end_headers()
                else:
                    self._login_page(wrong=bool(given))
                return
            if not self._authed():
                self._login_page()
                return
            if self.path.startswith("/api/eksport"):
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    for name in sorted(os.listdir(DATA)):
                        p = os.path.join(DATA, name)
                        if os.path.isfile(p) and name.endswith((".csv", ".json")):
                            z.write(p, name)
                b = buf.getvalue()
                fname = f"hata_data_{now():%Y%m%d_%H%M}.zip"
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return
            if self.path.startswith("/api/status"):
                q = dict(x.partition("=")[::2] for x in self.path.partition("?")[2].split("&") if x)
                self._send(200, json.dumps(snapshot(_SRV["fleet"], q.get("pair"), q.get("trades") == "1")), "application/json")
            elif self.path in ("/", "/index.html"):
                self._send(200, load_page(), "text/html; charset=utf-8")
            else:
                self._send(404, "tiada", "text/plain")

        def do_POST(self):
            if not self._authed():
                self._send(401, '{"ok":false}', "application/json")
                return
            if self.path.startswith("/api/settings"):
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                    err, restart = apply_settings(body)
                except Exception as e:
                    err, restart = f"Ralat: {e}", False
                if not err:
                    log("Tetapan dikemas kini dari papan pemuka" + (" (mula semula)" if restart else ""))
                    if restart:
                        RUN["restart"] = True
                self._send(200 if not err else 400, json.dumps({"ok": not err, "error": err, "restart": restart}), "application/json")
                return
            if self.path.startswith("/api/cmd/"):
                cmd = "/" + self.path.rsplit("/", 1)[-1]
                ok = cmd in ("/stop", "/mula", "/jual", "/status")
                if cmd.startswith("/jual_"):
                    pr, _, st = cmd[6:].partition("_")
                    ok = _SRV["fleet"].engine(pr.upper(), st) is not None
                if ok:
                    with UI_LOCK:
                        UI_CMDS.append(cmd)
                    self._send(200, '{"ok":true}', "application/json")
                    return
            self._send(400, '{"ok":false}', "application/json")

    try:
        host = "0.0.0.0" if (remote and pin) else "127.0.0.1"         # akses jauh hanya jika PIN ditetapkan
        srv = ThreadingHTTPServer((host, C.DASHBOARD_PORT), H)
        if remote and not pin:
            log("ALLOW_REMOTE = True tetapi DASHBOARD_PIN kosong: akses jauh DITUTUP demi keselamatan.")
        elif remote:
            log(f"Akses jauh dibuka pada port {C.DASHBOARD_PORT} (perlukan PIN). Guna melalui Tailscale sahaja.")
    except OSError as e:
        log(f"Papan pemuka gagal dibuka pada port {C.DASHBOARD_PORT}: {e}")
        return
    _SRV["server"] = srv
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{C.DASHBOARD_PORT}"
    log(f"Papan pemuka: {url}")
    if C.OPEN_BROWSER and not os.environ.get("HATA_NO_BROWSER"):
        try:
            webbrowser.open(url)
        except Exception:
            pass


class _Restart(Exception):
    pass


async def main():
    if not requests:
        sys.exit("Pakej 'requests' belum dipasang. Jalankan: pip install -r requirements.txt")
    load_settings()
    _STRATS.clear()
    RUN["restart"] = False
    tg = Telegram()
    fleet = Fleet(tg)
    names = ", ".join(LABELS[s] for s in strategies())
    coins = ", ".join(p.replace("MYR", "") for p in fleet.hubs)
    tg.send(f"Bot PAPER bermula. Syiling: {coins}. Strategi: {names}. Candle {C.TIMEFRAME} minit, "
            f"TP {C.TP_PCT}% SL {C.SL_PCT}%, saiz {rm(C.TRADE_SIZE_RM)}, modal {rm(C.PAPER_START_RM)} setiap akaun.")
    start_dashboard(fleet)

    async def watch():
        while not RUN["restart"]:
            await asyncio.sleep(1)

    tasks = [asyncio.create_task(c) for c in (feed_loop(fleet), command_loop(fleet), watch())]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()
    if RUN["restart"]:
        log("Bot dimulakan semula dengan tetapan baharu.")
        return "restart"
    for t in done:
        t.result()


# ------------------------------------------------------------------ Mod ujian
async def semak():
    print("1) Ambil harga melalui REST ...")
    try:
        pr = get_prices()
        for p in pairs():
            print(f"   {'OK' if p in pr else 'TIADA'}: {p} = {fp(pr[p][0]) if p in pr else '-'}")
    except Exception as e:
        print(f"   GAGAL: {e}")
    print("2) Ambil token WebSocket ...")
    try:
        print("   OK" if get_ws_token() else "   GAGAL: token kosong")
    except Exception as e:
        print(f"   GAGAL: {e}")
    if websockets:
        print("3) Sambung WebSocket dan tunggu 3 mesej (boleh ambil masa sehingga 1 minit) ...")
        try:
            await asyncio.wait_for(ws_feed(None, max_msgs=3), timeout=120)
            print("   OK")
        except Exception as e:
            print(f"   GAGAL: {e}  (bot masih boleh jalan guna REST)")
    print("Semakan selesai.")


def simulasi(days=10):
    """Harga rekaan, untuk semak logik bot sahaja. Keputusan TIDAK menggambarkan pasaran sebenar."""
    for f in os.listdir(DATA):
        os.remove(os.path.join(DATA, f))
    random.seed(42)
    load_settings()
    fleet = Fleet(Telegram())
    prices = {p: 10 ** random.uniform(-0.5, 5) for p in fleet.hubs}
    t = int(dt.datetime(2026, 1, 5, tzinfo=MYT).timestamp())
    for _ in range(days * 24 * 60 * 6):          # tick setiap 10 saat
        t += 10
        _sim_clock[0] = t
        for p, h in fleet.hubs.items():
            prices[p] *= math.exp(random.gauss(0, 0.0008))
            h.on_polled_price(prices[p], t)
    print("\n===== KEPUTUSAN SIMULASI (harga rekaan) =====")
    for h in fleet.hubs.values():
        for e in h.engines:
            s = e.st
            print(f"{e.coin:<5} {LABELS[e.strat]:<22} trade {s['n']:>3}, menang {s['wins']:>3}, untung/rugi {rm(s['total_pnl'])}")


if __name__ == "__main__":
    if SIM:
        simulasi()
    elif "--semak" in sys.argv:
        asyncio.run(semak())
    else:
        try:
            while asyncio.run(main()) == "restart":
                pass
        except KeyboardInterrupt:
            print("\nBot dihentikan. Data tersimpan dalam folder data/.")
