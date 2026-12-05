# Bot Sinyal Telegram Gold (XAU/USD) — H1 + M15

Bot Python untuk **Linux VPS** yang memantau **XAU/USD** (`XAUUSD`, `XAUUSDm`, `XAUUSD.vx`, `GOLD`) secara otomatis di sesi aktif **14:00–23:00 WIB**, dilengkapi:
- **Opsi 1 (`⏳ SIAP-SIAP`)**: Peringatan awal saat harga mendekati area pantulan `EMA21` agar Anda sempat membuka MT5 dan menyiapkan Lot.
- **Sinyal Konfirmasi + `Maks kejar`**: Kartu siap salin (`Entry`, `Maks kejar`, `SL`, `TP 1`, `TP 2`) + **Saran Lot Otomatis Standard & Cent**.
- **Auto Break-Even & Pelacak Hasil**: Otomatis membalas pesan sinyal saat `TP 1 HIT` (lalu menggeser pantauan SL ke Entry / Break-Even), `TP 2 HIT`, `BREAK-EVEN`, atau `SL HIT`.
- **Daily Loss Guard & News Filter**: Otomatis berhenti sementara jika sudah 2× SL dalam 1 hari WIB (`MAX_SL_PER_DAY=2`) atau dekat rilis berita merah USD (NFP, CPI, FOMC).

---

## 1. Perintah Penting
- **Tes unit**: `python -m unittest test_strategy.py -v`
- **Tes koneksi Telegram**: `python main.py --test-telegram`
- **Deteksi Chat ID**: `python main.py --detect-chat-id`
- **Backtest historis**: `python backtest.py --bars-h1 1500 --bars-m15 4500`
- **Jalankan 24/7 di VPS**: lihat bagian `screen` / `systemd` di [gold-signal-bot.service.example](file:///c:/Users/902154/Music/bot/gold-signal-bot.service.example).
