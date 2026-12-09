# ============================================================
#  TETAPAN BOT HATA (v1.4 - MOD PAPER)
#  Ubah nilai di bawah, simpan fail, kemudian jalankan semula bot.
#  Mod Paper TIDAK guna duit sebenar dan TIDAK perlukan API key.
# ============================================================

# --- Pasaran ---
# Syiling yang dijalankan serentak. Semua di bawah berstatus PATUH SYARIAH dalam senarai SC
# dan paling aktif didagangkan di Hata (MYR). Syiling yang sunyi (dagangan harian sangat kecil)
# sengaja tidak dimasukkan kerana keputusan paper tidak realistik.
# Pilihan patuh Syariah lain di Hata: LTCMYR, BCHMYR, LINKMYR, AVAXMYR, UNIMYR, DOTMYR, ATOMMYR, WLDMYR
PAIRS = ["BTCMYR", "ETHMYR", "SOLMYR", "XRPMYR", "ADAMYR", "XLMMYR"]
TIMEFRAME = 5            # saiz candle dalam minit: 1, 5, 15, 30, 60 atau 240

# --- Strategi masuk (semua dalam senarai dijalankan SERENTAK, setiap satu ada akaun paper sendiri) ---
# "rsi"      : beli bila RSI(14) jatuh bawah RSI_LEVEL (terlebih jual)
# "ma"       : beli bila MA pantas silang ke atas MA perlahan
# "breakout" : beli bila candle tutup melepasi paras tertinggi BREAKOUT_N candle
# "limit"    : beli bila harga turun ke LIMIT_PRICE (RM) - hanya aktif jika LIMIT_PRICE bukan 0
STRATEGIES = ["rsi", "ma", "breakout"]
RSI_LEVEL = 30
MA_FAST = 9
MA_SLOW = 21
BREAKOUT_N = 20
LIMIT_PRICE = 0          # hanya sesuai jika PAIRS ada satu syiling sahaja (contoh BTC: 190000)

# --- Strategi keluar ---
TP_PCT = 1.5             # take profit: +1.5% dari harga beli
SL_PCT = 1.0             # cut loss:   -1.0% dari harga beli
MAX_HOLD_MIN = 0         # jual paksa selepas sekian minit (0 = tiada had)

# --- Saiz dan kos ---
PAPER_START_RM = 1000    # modal olok-olok permulaan (untuk SETIAP strategi)
TRADE_SIZE_RM = 300      # jumlah RM setiap trade (minimum Hata: RM10)
FEE_PCT = 0.40           # yuran taker Hata, tier asas (0.1-0.4% ikut volum 30 hari). Order maker = 0%
SLIP_PCT = 0.05          # slippage jika order book tidak dapat dibaca
BOOK_PRICING = True      # paper trade guna harga order book sebenar (ask untuk beli, bid untuk jual)
ORDER_MODE = "taker"     # "taker" = beli/jual serta-merta (yuran 0.40%); "maker" = order limit (yuran 0%, mungkin tak dipenuhi)
MAKER_WAIT_MIN = 10      # mod maker: batalkan order limit jika tidak dipenuhi dalam sekian minit

# --- Brek keselamatan ---
MAX_TRADES_PER_DAY = 5   # had trade sehari
MAX_DAILY_LOSS_RM = 50   # bila rugi hari ini capai jumlah ini, bot berhenti beli hingga esok

# --- Telegram (pilihan; biar kosong jika belum ada) ---
TELEGRAM_TOKEN = ""      # dari @BotFather
TELEGRAM_CHAT_ID = ""    # ID chat anda (dari @userinfobot)

# --- Sambungan Hata (jangan ubah kecuali Hata tukar alamat) ---
API_BASE = "https://my-api.hata.io"
TOKEN_URL = "https://api.hata.io/auth/api/v2/my/user-stream-key"
WS_URL = "wss://websocket-my.hata.io/sapi/connection/websocket"
USE_WEBSOCKET = True     # jika WebSocket bermasalah, bot tukar ke mod tinjau harga (REST)
POLL_SECONDS = 10        # selang tinjau harga dalam mod REST

# --- Papan pemuka (aplikasi dalam browser) ---
DASHBOARD_PORT = 8765    # buka http://127.0.0.1:8765 jika browser tidak terbuka sendiri
OPEN_BROWSER = True      # buka papan pemuka secara automatik bila bot mula (dalam Termux, buka sendiri dalam Chrome)

# --- Akses jauh (contoh: intai dari telefon melalui Tailscale) ---
# Biar False kecuali anda sudah pasang Tailscale. PIN WAJIB diisi jika True.
ALLOW_REMOTE = False
DASHBOARD_PIN = ""       # contoh: "482915" (jangan guna tarikh lahir)

# --- Reka bentuk papan pemuka dimuat dari GitHub (kosongkan untuk guna salinan tempatan sahaja) ---
DASHBOARD_URL = "https://raw.githubusercontent.com/abyssx-source/hata-scalper-app/main/app/src/main/python/dashboard.html"
