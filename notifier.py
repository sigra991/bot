"""Telegram Bot API notifier for signals, pre-alerts, outcome replies, and chat ID discovery."""

from datetime import timedelta, timezone
import html
from typing import Optional

import pandas as pd
import requests

from strategy import PreAlert, Signal
from tracker import ActiveSignal

WIB_TZ = timezone(timedelta(hours=7))


class TelegramNotifyError(RuntimeError):
    """Raised when Telegram fails to accept a message."""


def format_pre_alert_message(
    pre_alert: PreAlert,
    lot_standard: float,
    lot_cent: float,
    balance_usd: float,
    risk_percent: float,
) -> str:
    """Format an early heads-up alert when price approaches the EMA21 pullback zone."""
    action = "BUY" if pre_alert.direction == "BUY" else "SELL"
    bar_wib = pre_alert.bar_time.tz_convert(WIB_TZ).strftime("%d %b %Y | %H:%M WIB")
    return (
        f"<b>⏳ SIAP-SIAP {action} — XAUUSD (GOLD)</b>\n"
        f"<i>Harga mulai mendekati area pantulan!</i>\n"
        f"🕒 {bar_wib}\n\n"
        f"📍 <b>Harga Sekarang:</b> <code>{pre_alert.current_price:.2f}</code>\n"
        f"🎯 <b>Area Pantau (EMA21):</b> <code>{pre_alert.zone_price:.2f}</code>\n\n"
        f"💼 <b>Siapkan Lot</b> <i>(Modal ${balance_usd:,.0f} • Risk {risk_percent:.1f}%)</i>\n"
        f"• <b>Akun Standard:</b> <code>{lot_standard:.2f}</code> lot <i>(XAUUSD.vx / XAUUSDm)</i>\n"
        f"• <b>Akun Cent:</b> <code>{lot_cent:.2f}</code> lot <i>(XAUUSD.vxc / XAUUSDc)</i>\n\n"
        f"ℹ️ <i>Buka MT5 &amp; siapkan lot dulu. Jangan entry sebelum pesan konfirmasi resmi keluar.</i>"
    )


def format_signal_message(
    signal: Signal,
    lot_standard: float,
    lot_cent: float,
    balance_usd: float,
    risk_percent: float,
) -> str:
    """Format a zero-math, tap-to-copy Telegram signal card for MT5 traders."""
    badge = "🟢 BUY" if signal.direction == "BUY" else "🔴 SELL"
    bar_wib = signal.bar_time.tz_convert(WIB_TZ).strftime("%d %b %Y | %H:%M WIB")
    sl_sign = "-" if signal.direction == "BUY" else "+"
    tp_sign = "+" if signal.direction == "BUY" else "-"

    return (
        f"<b>{badge} — XAUUSD (GOLD)</b>\n"
        f"<i>MT5: XAUUSD • XAUUSDm • XAUUSD.vx • GOLD</i>\n"
        f"🕒 {bar_wib}\n\n"
        f"📍 <b>Entry:</b> <code>{signal.entry:.2f}</code>  <i>(Maks kejar: {signal.max_entry_price:.2f})</i>\n"
        f"🛑 <b>SL:</b> <code>{signal.sl:.2f}</code>  <i>({sl_sign}${signal.sl_distance:.2f})</i>\n"
        f"🎯 <b>TP 1:</b> <code>{signal.tp1:.2f}</code>  <i>({tp_sign}${signal.tp1_distance:.2f} • 1:1.5)</i>\n"
        f"🏆 <b>TP 2:</b> <code>{signal.tp2:.2f}</code>  <i>({tp_sign}${signal.tp2_distance:.2f} • 1:2.5)</i>\n\n"
        f"💼 <b>Saran Lot</b> <i>(Modal ${balance_usd:,.0f} • Risk {risk_percent:.1f}%)</i>\n"
        f"• <b>Akun Standard:</b> <code>{lot_standard:.2f}</code> lot <i>(XAUUSD.vx / XAUUSDm)</i>\n"
        f"• <b>Akun Cent:</b> <code>{lot_cent:.2f}</code> lot <i>(XAUUSD.vxc / XAUUSDc)</i>\n"
        f"⚠️ <i>Jangan pakai lot Cent di akun Standard.</i>\n\n"
        f"📊 <i>{html.escape(signal.reason)}</i>"
    )


def format_outcome_message(
    active: ActiveSignal,
    outcome: str,
    bar_time: pd.Timestamp,
) -> str:
    """Format a reply message when TP1, TP2, Break-Even, or SL is hit."""
    time_wib = bar_time.tz_convert(WIB_TZ).strftime("%d %b %Y %H:%M WIB")
    if outcome == "TP1_HIT":
        return (
            f"🎯 <b>TP 1 HIT ({active.direction} XAUUSD / GOLD)</b>\n"
            f"Target TP 1 <code>{active.tp1:.2f}</code> tercapai pada {time_wib}.\n"
            f"<i>Amankan profit sebagian &amp; geser SL ke Entry (<code>{active.entry:.2f}</code>) agar bebas risiko!</i>"
        )
    if outcome == "TP2_HIT":
        return (
            f"🏆 <b>TP 2 HIT — FULL TARGET ({active.direction} XAUUSD / GOLD)</b>\n"
            f"Target TP 2 <code>{active.tp2:.2f}</code> tercapai pada {time_wib}."
        )
    if outcome == "BE_HIT":
        return (
            f"🛡️ <b>BREAK-EVEN / IMPAS ({active.direction} XAUUSD / GOLD)</b>\n"
            f"Harga kembali ke SL Entry <code>{active.entry:.2f}</code> pada {time_wib} setelah TP 1 tercapai.\n"
            f"<i>Modal tetap aman (profit TP 1 sudah diamankan).</i>"
        )
    return (
        f"🛑 <b>SL HIT ({active.direction} XAUUSD / GOLD)</b>\n"
        f"Stop Loss <code>{active.sl:.2f}</code> tersentuh pada {time_wib}.\n"
        f"<i>Tetap disiplin risiko, bot menunggu setup valid berikutnya.</i>"
    )


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    reply_to_message_id: Optional[int] = None,
    timeout: int = 15,
) -> int:
    """Send an HTML-formatted message and return its Telegram message_id."""
    if not bot_token or not chat_id:
        raise TelegramNotifyError("TELEGRAM_BOT_TOKEN atau TELEGRAM_CHAT_ID belum diisi.")

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload: dict = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_to_message_id is not None:
        payload["reply_to_message_id"] = reply_to_message_id

    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise TelegramNotifyError(f"Gagal mengirim pesan Telegram: {exc}") from exc

    if not data.get("ok"):
        raise TelegramNotifyError(f"Telegram API error: {data.get('description', data)}")
    return int(data["result"]["message_id"])


def detect_chat_targets(bot_token: str, timeout: int = 15) -> list[dict]:
    """Read recent getUpdates chats/channels to discover TELEGRAM_CHAT_ID."""
    if not bot_token:
        raise TelegramNotifyError("TELEGRAM_BOT_TOKEN belum diisi.")
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    try:
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise TelegramNotifyError(f"Gagal memanggil getUpdates: {exc}") from exc

    if not data.get("ok"):
        raise TelegramNotifyError(f"Telegram getUpdates error: {data.get('description', data)}")

    seen: dict[int, dict] = {}
    for upd in data.get("result", []):
        for key in ("message", "channel_post", "my_chat_member"):
            item = upd.get(key)
            if item and "chat" in item:
                chat = item["chat"]
                seen[int(chat["id"])] = {
                    "id": int(chat["id"]),
                    "type": chat.get("type", ""),
                    "title": chat.get("title") or chat.get("username") or chat.get("first_name", ""),
                }
    return list(seen.values())
