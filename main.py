"""24/7 Linux/Windows runner for the Gold (XAU/USD) H1+M15 Telegram signal bot."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import signal as sys_signal
import sys
import time
from typing import Optional

from market_data import MarketDataError, fetch_candles
from news_filter import check_high_impact_usd_news, load_or_refresh_calendar
from notifier import (
    TelegramNotifyError,
    detect_chat_targets,
    format_outcome_message,
    format_pre_alert_message,
    format_signal_message,
    send_telegram_message,
)
from strategy import StrategyConfig, calculate_dual_lots, evaluate_signal
from tracker import (
    evaluate_bar_outcome,
    load_active_signal,
    save_active_signal,
    signal_to_active,
)

WIB_TZ = timezone(timedelta(hours=7))
BASE_DIR = Path(__file__).resolve().parent
ACTIVE_SIGNAL_PATH = BASE_DIR / "active_signal.json"
DAILY_STATE_PATH = BASE_DIR / "daily_state.json"
NEWS_CACHE_PATH = BASE_DIR / "news_cache.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("gold-signal-bot")


def load_env_file(path: Path) -> None:
    """Load simple KEY=VALUE lines from .env without overriding existing env vars."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def is_forex_market_open_wib(now_wib: datetime) -> bool:
    """Forex/Gold spot closes Sat ~04:00 WIB and reopens Mon ~05:00 WIB."""
    wd = now_wib.weekday()
    if wd == 5 and now_wib.hour >= 4:
        return False
    if wd == 6:
        return False
    if wd == 0 and now_wib.hour < 5:
        return False
    return True


def is_within_session(now_wib: datetime, start_hour: int, end_hour: int) -> bool:
    """Check whether current WIB hour falls inside [start_hour, end_hour)."""
    if start_hour == end_hour:
        return True
    hour = now_wib.hour
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def seconds_until_next_m15_close(now_utc: datetime, buffer_seconds: int = 95) -> float:
    """Return seconds to wait until the next 15-minute candle closes + buffer."""
    next_slot_min = ((now_utc.minute // 15) + 1) * 15
    target = now_utc.replace(second=0, microsecond=0) + timedelta(
        minutes=next_slot_min - now_utc.minute
    )
    target += timedelta(seconds=buffer_seconds)
    return max(1.0, (target - now_utc).total_seconds())


def build_strategy_config() -> StrategyConfig:
    return StrategyConfig(
        min_adx_h1=float(os.getenv("MIN_ADX_H1", "20")),
        sl_atr_multiplier=float(os.getenv("SL_ATR_MULTIPLIER", "1.5")),
        min_sl_usd=float(os.getenv("MIN_SL_USD", "3.0")),
        tp1_rr=float(os.getenv("TP1_RR", "1.5")),
        tp2_rr=float(os.getenv("TP2_RR", "2.5")),
    )


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def get_daily_sl_count(path: Path, day_str: str) -> int:
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("date") == day_str:
            return int(data.get("sl_count", 0))
    except (ValueError, OSError):
        pass
    return 0


def increment_daily_sl_count(path: Path, day_str: str) -> int:
    count = get_daily_sl_count(path, day_str) + 1
    path.write_text(json.dumps({"date": day_str, "sl_count": count}), encoding="utf-8")
    return count


def run_check(
    symbol: str,
    api_key: str,
    bot_token: str,
    chat_id: str,
    cfg: StrategyConfig,
    last_bar_time: Optional[object],
    bars_since_last_signal: int,
    cooldown_bars: int,
    balance_usd: float,
    risk_percent: float,
    news_filter_enabled: bool,
    news_pause_minutes: int,
    track_outcomes: bool,
    break_even_on_tp1: bool = True,
    max_sl_per_day: int = 2,
    pre_alert_enabled: bool = True,
    bars_since_last_pre_alert: int = 99,
    pre_alert_cooldown_bars: int = 4,
    dry_run: bool = False,
) -> tuple[Optional[object], int, int]:
    """Fetch H1/M15 candles, track active signal outcome, and emit pre-alerts or new signals."""
    # Twelve Data can lag 60-100s after :00/:15/:30/:45 before publishing the new bar.
    for attempt in range(3):
        m15 = fetch_candles(symbol=symbol, interval="15min", api_key=api_key, outputsize=120)
        closed_m15 = m15.iloc[-2]
        bar_time = closed_m15["datetime"]
        if last_bar_time is None or bar_time > last_bar_time or attempt == 2:
            break
        logger.info("Candle M15 baru belum muncul di Twelve Data, tunggu 30 detik (cek %d/2)...", attempt + 1)
        time.sleep(30)

    if last_bar_time is not None and bar_time <= last_bar_time:
        logger.info("Candle M15 %s sudah dievaluasi sebelumnya.", bar_time)
        return last_bar_time, bars_since_last_signal, bars_since_last_pre_alert

    bars_since_last_signal += 1
    bars_since_last_pre_alert += 1
    day_wib = bar_time.tz_convert(WIB_TZ).strftime("%Y-%m-%d")

    # 1. Update active signal outcome before looking for a new entry.
    active = load_active_signal(ACTIVE_SIGNAL_PATH) if track_outcomes else None
    if active is not None:
        outcome, updated_active = evaluate_bar_outcome(
            active=active,
            bar_high=float(closed_m15["high"]),
            bar_low=float(closed_m15["low"]),
            bar_time_iso=bar_time.isoformat(),
            break_even_on_tp1=break_even_on_tp1,
        )
        if outcome is not None:
            if outcome == "SL_HIT" and not dry_run:
                increment_daily_sl_count(DAILY_STATE_PATH, day_wib)
            reply_text = format_outcome_message(active=active, outcome=outcome, bar_time=bar_time)
            if dry_run:
                logger.info("DRY RUN - Outcome reply:\n%s", reply_text)
            else:
                send_telegram_message(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    text=reply_text,
                    reply_to_message_id=active.message_id,
                )
                logger.info("Outcome %s dikirim ke Telegram.", outcome)
            save_active_signal(ACTIVE_SIGNAL_PATH, updated_active)
            active = updated_active

        if active is not None:
            logger.info("Sinyal %s masih aktif (%s). Menahan sinyal baru.", active.direction, active.status)
            return bar_time, bars_since_last_signal, bars_since_last_pre_alert

    # 2. Enforce Daily Loss Guard (stop after max_sl_per_day full SL hits in one WIB day).
    if max_sl_per_day > 0 and get_daily_sl_count(DAILY_STATE_PATH, day_wib) >= max_sl_per_day:
        logger.info("Daily Loss Guard aktif (%d SL hari ini). Berhenti mencari sinyal hingga besok.", max_sl_per_day)
        return bar_time, bars_since_last_signal, bars_since_last_pre_alert

    # 3. Check USD High-Impact economic calendar guard.
    if news_filter_enabled:
        events = load_or_refresh_calendar(NEWS_CACHE_PATH)
        blocked, event_title = check_high_impact_usd_news(
            events=events,
            now_utc=datetime.now(timezone.utc),
            pause_minutes=news_pause_minutes,
        )
        if blocked:
            logger.info("Sinyal ditahan oleh News Filter: dekat rilis '%s'.", event_title)
            return bar_time, bars_since_last_signal, bars_since_last_pre_alert

    # 4. Evaluate H1 + M15 confluence.
    h1 = fetch_candles(symbol=symbol, interval="1h", api_key=api_key, outputsize=250)
    result = evaluate_signal(h1=h1, m15=m15, symbol=symbol, config=cfg)
    logger.info("Candle M15 %s | %s", bar_time, result.reason)

    if result.signal is None:
        if (
            pre_alert_enabled
            and result.pre_alert is not None
            and bars_since_last_pre_alert > pre_alert_cooldown_bars
            and bars_since_last_signal > cooldown_bars
        ):
            lot_std, lot_cent = calculate_dual_lots(
                balance_usd=balance_usd,
                risk_percent=risk_percent,
                sl_distance=result.pre_alert.est_sl_distance,
            )
            pre_msg = format_pre_alert_message(
                pre_alert=result.pre_alert,
                lot_standard=lot_std,
                lot_cent=lot_cent,
                balance_usd=balance_usd,
                risk_percent=risk_percent,
            )
            if dry_run:
                logger.info("DRY RUN - Pre-alert:\n%s", pre_msg)
            else:
                send_telegram_message(bot_token=bot_token, chat_id=chat_id, text=pre_msg)
                logger.info("Pre-alert SIAP-SIAP %s dikirim ke Telegram.", result.pre_alert.direction)
            return bar_time, bars_since_last_signal, 0

        return bar_time, bars_since_last_signal, bars_since_last_pre_alert

    if bars_since_last_signal <= cooldown_bars:
        logger.info(
            "Sinyal %s ditahan oleh cooldown (%d/%d bar).",
            result.signal.direction,
            bars_since_last_signal,
            cooldown_bars,
        )
        return bar_time, bars_since_last_signal, bars_since_last_pre_alert

    lot_std, lot_cent = calculate_dual_lots(
        balance_usd=balance_usd,
        risk_percent=risk_percent,
        sl_distance=result.signal.sl_distance,
    )
    msg = format_signal_message(
        signal=result.signal,
        lot_standard=lot_std,
        lot_cent=lot_cent,
        balance_usd=balance_usd,
        risk_percent=risk_percent,
    )
    if dry_run:
        logger.info("DRY RUN - Pesan yang akan dikirim:\n%s", msg)
    else:
        msg_id = send_telegram_message(bot_token=bot_token, chat_id=chat_id, text=msg)
        if track_outcomes:
            save_active_signal(ACTIVE_SIGNAL_PATH, signal_to_active(result.signal, message_id=msg_id))
        logger.info(
            "Sinyal %s terkirim (Entry=%.2f, Maks=%.2f, SL=%.2f, TP1=%.2f, TP2=%.2f).",
            result.signal.direction,
            result.signal.entry,
            result.signal.max_entry_price,
            result.signal.sl,
            result.signal.tp1,
            result.signal.tp2,
        )

    return bar_time, 0, 0


def run_test_mode(symbol: str, api_key: str, bot_token: str, chat_id: str) -> int:
    """Verify Twelve Data fetch and Telegram delivery end-to-end."""
    logger.info("Menguji koneksi market data Twelve Data untuk %s...", symbol)
    try:
        m15 = fetch_candles(symbol=symbol, interval="15min", api_key=api_key, outputsize=5)
        latest = m15.iloc[-1]
        price_info = f"{symbol} close terakhir: {latest['close']:.2f} ({latest['datetime']})"
        logger.info("Market data OK -> %s", price_info)
    except MarketDataError as exc:
        logger.error("Tes market data gagal: %s", exc)
        return 1

    test_msg = (
        f"✅ <b>Tes Koneksi Bot Sinyal Gold Berhasil</b>\n"
        f"Data terbaru: <code>{price_info}</code>\n"
        f"Bot siap memantau H1 + M15 secara otomatis."
    )
    try:
        send_telegram_message(bot_token=bot_token, chat_id=chat_id, text=test_msg)
        logger.info("Pesan tes berhasil dikirim ke Telegram.")
    except TelegramNotifyError as exc:
        logger.error("Tes Telegram gagal: %s", exc)
        return 1
    return 0


def run_detect_chat_id(bot_token: str) -> int:
    """Print available Telegram chat IDs from recent bot updates."""
    try:
        chats = detect_chat_targets(bot_token)
    except TelegramNotifyError as exc:
        logger.error("Gagal mendeteksi Chat ID: %s", exc)
        return 1

    if not chats:
        print(
            "Belum ada update masuk ke bot. Kirim /start ke bot Anda di Telegram "
            "(atau post pesan di Channel tempat bot menjadi Admin), lalu jalankan ulang perintah ini."
        )
        return 1

    print("Chat ID yang terdeteksi:")
    for c in chats:
        print(f"- ID: {c['id']} | Tipe: {c['type']} | Nama: {c['title']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Bot Sinyal Gold H1+M15 -> Telegram")
    parser.add_argument("--once", action="store_true", help="Jalankan 1x pengecekan lalu keluar.")
    parser.add_argument("--dry-run", action="store_true", help="Jangan kirim pesan ke Telegram.")
    parser.add_argument(
        "--ignore-session",
        action="store_true",
        help="Abaikan filter jam sesi WIB (berguna saat tes di luar jam aktif).",
    )
    parser.add_argument(
        "--test-telegram",
        action="store_true",
        help="Uji koneksi Twelve Data & kirim pesan tes ke Telegram.",
    )
    parser.add_argument(
        "--detect-chat-id",
        action="store_true",
        help="Cari TELEGRAM_CHAT_ID otomatis dari pesan/channel terbaru.",
    )
    args = parser.parse_args()

    load_env_file(BASE_DIR / ".env")

    api_key = os.getenv("TWELVEDATA_API_KEY", "").strip()
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    symbol = os.getenv("SYMBOL", "XAU/USD").strip()
    session_start = int(os.getenv("SESSION_START_WIB", "14"))
    session_end = int(os.getenv("SESSION_END_WIB", "23"))
    cooldown_bars = int(os.getenv("COOLDOWN_BARS_M15", "2"))
    balance_usd = float(os.getenv("ACCOUNT_BALANCE_USD", "1000"))
    risk_percent = float(os.getenv("RISK_PERCENT", "1.0"))
    news_filter_enabled = _env_bool("NEWS_FILTER_ENABLED", True)
    news_pause_minutes = int(os.getenv("NEWS_PAUSE_MINUTES", "45"))
    track_outcomes = _env_bool("TRACK_OUTCOMES", True)
    break_even_on_tp1 = _env_bool("TRACK_BREAK_EVEN_ON_TP1", True)
    max_sl_per_day = int(os.getenv("MAX_SL_PER_DAY", "2"))
    pre_alert_enabled = _env_bool("PRE_ALERT_ENABLED", True)
    pre_alert_cooldown_bars = int(os.getenv("PRE_ALERT_COOLDOWN_BARS", "4"))
    cfg = build_strategy_config()

    if args.detect_chat_id:
        return run_detect_chat_id(bot_token=bot_token)

    if args.test_telegram:
        return run_test_mode(symbol=symbol, api_key=api_key, bot_token=bot_token, chat_id=chat_id)

    stop_requested = False

    def _handle_stop(signum, _frame):
        nonlocal stop_requested
        logger.info("Menerima sinyal berhenti (%s), menutup bot dengan aman...", signum)
        stop_requested = True

    sys_signal.signal(sys_signal.SIGINT, _handle_stop)
    if hasattr(sys_signal, "SIGTERM"):
        sys_signal.signal(sys_signal.SIGTERM, _handle_stop)

    last_bar_time = None
    bars_since_last_signal = cooldown_bars + 1
    bars_since_last_pre_alert = pre_alert_cooldown_bars + 1

    logger.info(
        "Bot aktif | Symbol=%s | Sesi=%02d:00-%02d:00 WIB | PreAlert=%s | BE=%s | MaxSL/Day=%d",
        symbol,
        session_start,
        session_end,
        pre_alert_enabled,
        break_even_on_tp1,
        max_sl_per_day,
    )

    while not stop_requested:
        now_utc = datetime.now(timezone.utc)
        now_wib = now_utc.astimezone(WIB_TZ)

        market_open = is_forex_market_open_wib(now_wib)
        in_session = is_within_session(now_wib, session_start, session_end)

        if args.ignore_session or (market_open and in_session):
            try:
                last_bar_time, bars_since_last_signal, bars_since_last_pre_alert = run_check(
                    symbol=symbol,
                    api_key=api_key,
                    bot_token=bot_token,
                    chat_id=chat_id,
                    cfg=cfg,
                    last_bar_time=last_bar_time,
                    bars_since_last_signal=bars_since_last_signal,
                    cooldown_bars=cooldown_bars,
                    balance_usd=balance_usd,
                    risk_percent=risk_percent,
                    news_filter_enabled=news_filter_enabled,
                    news_pause_minutes=news_pause_minutes,
                    track_outcomes=track_outcomes,
                    break_even_on_tp1=break_even_on_tp1,
                    max_sl_per_day=max_sl_per_day,
                    pre_alert_enabled=pre_alert_enabled,
                    bars_since_last_pre_alert=bars_since_last_pre_alert,
                    pre_alert_cooldown_bars=pre_alert_cooldown_bars,
                    dry_run=args.dry_run,
                )
            except (MarketDataError, TelegramNotifyError) as exc:
                logger.error("Error saat siklus pengecekan: %s", exc)
            except Exception:
                logger.exception("Error tidak terduga saat siklus pengecekan.")
        else:
            logger.info(
                "Di luar jam aktif (%s | market_open=%s, in_session=%s). Menunggu candle berikutnya.",
                now_wib.strftime("%Y-%m-%d %H:%M WIB"),
                market_open,
                in_session,
            )

        if args.once:
            break

        wait_seconds = seconds_until_next_m15_close(datetime.now(timezone.utc), buffer_seconds=95)
        logger.info("Menunggu %.0f detik hingga penutupan candle M15 berikutnya...", wait_seconds)
        slept = 0.0
        while slept < wait_seconds and not stop_requested:
            chunk = min(2.0, wait_seconds - slept)
            time.sleep(chunk)
            slept += chunk

    return 0


if __name__ == "__main__":
    sys.exit(main())
