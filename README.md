# Bot Sinyal Telegram Gold (XAU/USD) — H1 + M15

Bot Python untuk **Linux VPS** yang menganalisis Gold (**XAU/USD**) secara otomatis pada timeframe **H1** dan **M15**, dilengkapi **Saran Lot Otomatis (Standard & Cent)**, **Filter Berita Merah USD**, **Pelacak Hasil Otomatis (`TP 1 HIT`, `TP 2 HIT`, `SL HIT`)**, dan **Backtest CLI**.

> **Catatan Lisensi & Risiko**:
> - Paket Free Twelve Data hanya untuk evaluasi/penggunaan pribadi; untuk distribusi komersial/publik (*go nasional*), gunakan paket berbayar Twelve Data.
> - Tidak ada sistem trading yang menjamin 100% profit. Selalu uji dengan `backtest.py` dan *forward test* di akun Demo sebelum dipakai dengan modal besar.

---

## 1. Alur Kerja Bot
1. **Sinkron Penutupan M15**: Evaluasi berjalan setiap candle M15 menutup (`:00`, `:15`, `:30`, `:45` + 10 detik) di jam sesi aktif (**13:00–23:00 WIB**).
2. **Pelacak Hasil Sinyal (`tracker.py`)**: Jika ada sinyal aktif, bot mengecek apakah `TP 1`, `TP 2`, atau `SL` tersentuh dan otomatis membalas pesan sinyal awal di Telegram.
3. **Filter Berita Merah USD (`news_filter.py`)**: Menahan pembukaan sinyal baru ±45 menit di sekitar rilis berita USD berdampak tinggi (NFP, CPI, FOMC) dari kalender Fair Economy / Forex Factory (cache lokal 6 jam).
4. **Konfluensi H1 + M15 (`strategy.py`)**:
   - **H1**: `EMA50`, `EMA200`, `Close`, dan `ADX(14) >= 20` harus searah.
   - **M15**: Pullback ke area `EMA21` dengan `RSI(14)` sehat dan bukan candle *spike* ekstrem (`> 3x ATR`).
   - **Lot Otomatis**: Menghitung `Lot Standard` (`100 oz/lot`) dan `Lot Cent` (`1 oz/lot`) sekaligus sesuai `ACCOUNT_BALANCE_USD` dan `RISK_PERCENT` di `.env`.

---

## 2. Cara Mendapatkan `TELEGRAM_CHAT_ID` & Mengetes Bot
1. Buka bot Telegram Anda (`@sigra007_bot`), lalu klik **Start** (atau masukkan `@sigra007_bot` sebagai **Admin** di Channel/Grup VIP tujuan dan kirim 1 pesan).
2. Jalankan deteksi Chat ID otomatis:
   ```bash
   python main.py --detect-chat-id
   ```
3. Salin angka `ID` yang muncul ke baris `TELEGRAM_CHAT_ID=` di file `.env`.
4. Tes koneksi market data & Telegram:
   ```bash
   python main.py --test-telegram
   ```

---

## 3. Uji Backtest Historis Sebelum Live
Jalankan backtest langsung dengan data historis Twelve Data:
```bash
python backtest.py --bars-h1 1000 --bars-m15 3000
```

---

## 4. Pasang 24/7 di Linux VPS (Ubuntu / Debian)
```bash
sudo apt update && sudo apt install -y python3 python3-venv
cd /opt/gold-signal-bot

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```
Salin `gold-signal-bot.service.example` ke `/etc/systemd/system/gold-signal-bot.service`, sesuaikan `User=` dan path, lalu jalankan:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now gold-signal-bot
sudo journalctl -u gold-signal-bot -f
```

---

## 5. Contoh Output Telegram
```text
🟢 BUY (BELI) — GOLD (XAUUSD / XAUUSDm / GOLD)
Timeframe: H1 Trend + M15 Entry | 04 Dec 2026 19:30 WIB

Entry : 2650.00
SL    : 2644.50 (-$5.50)
TP 1  : 2658.25 (+$8.25 | RR 1:1.5)
TP 2  : 2663.75 (+$13.75 | RR 1:2.5)

Saran Lot Otomatis (Patokan Modal $1,000 | Risk 1.0%):
• Akun Standard (XAUUSD / XAUUSDm / XAUUSD.vx): 0.02 lot
• Akun Cent (XAUUSDc / XAUUSD.vxc): 1.82 lot
⚠️ Gunakan lot Cent HANYA di akun Cent!
```
# bot
