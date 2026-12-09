"""Titik masuk bot dalam app Android (dipanggil oleh BotService)."""
import asyncio
import os
import time
import traceback


def run(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    os.environ["HATA_DATA_DIR"] = data_dir
    os.environ["HATA_NO_BROWSER"] = "1"
    import bot
    while True:                      # mulakan semula jika bot ralat
        try:
            asyncio.run(bot.main())
        except Exception:
            traceback.print_exc()
        time.sleep(10)
