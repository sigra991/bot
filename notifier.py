"""Telegram Bot API notifier for signals, outcome replies, and chat ID discovery."""

from datetime import timedelta, timezone
import html
from typing import Optional

import pandas as pd
import requests

from strategy import Signal
from tracker import ActiveSignal

WIB_TZ = timezone(timedelta(hours=7))


class TelegramNotifyError(RuntimeError):
    """Raised when Telegram fails to accept a message."""


def format_signal_message(
    signal: Signal,
    lot_standard: float,
    lot_cent: float,
    balance_usd: float,
    risk_percent: float,
) -> str:
    """Format a zero-math, copy-ready Telegram signal card for MT5 traders."""
    badge = "🟢 BUY (BELI)" if signal.direction == "BUY" else "🔴 SELL (JUAL)"
    bar_wib = signal.bar_time.tz_convert(WIB_TZ).strftime("%d %b %Y %H:%M WIB")
    sl_sign = "-" if signal.direction == "BUY" else "+"
    tp_sign = "+" if signal.direction == "BUY" else "-"

    return (
        f"<b>{badge} — GOLD (XAUUSD / XAUUSDm / GOLD)</b>\n"
        f"Timeframe: <b>H1 Trend + M15 Entry</b> | <code>{bar_wib}</code>\n\n"
        f"<b>Entry :</b> <code>{signal.entry:.2f}</code>\n"
        f"<b>SL    :</b> <code>{signal.sl:.2f}</code> ({sl_sign}${signal.sl_distance:.2f})\n"
        f"<b>TP 1  :</b> <code>{signal.tp1:.2f}</code> ({tp_sign}${signal.tp1_distance:.2f} | RR 1:1.5)\n"
        f"<b>TP 2  :</b> <code>{signal.tp2:.2f}</code> ({tp_sign}${signal.tp2_distance:.2f} | RR 1:2.5)\n\n"
        f"<b>Saran Lot Otomatis</b> <i>(Patokan Modal ${balance_usd:,.0f} | Risk {risk_percent:.1f}%):</i>\n"
        f"• <b>Akun Standard</b> (<code>XAUUSD</code> / <code>XAUUSDm</code> / <code>XAUUSD.vx</code>): <code>{lot_standard:.2f} lot</code>\n"
        f"• <b>Akun Cent</b> (<code>XAUUSDc</code> / <code>XAUUSD.vxc</code>): <code>{lot_cent:.2f} lot</code>\n"
        f"⚠️ <i>Gunakan lot Cent HANYA di akun Cent!</i>\n\n"
        f"<i>Analisa:</i> {html.escape(signal.reason)}\n"
        f"<i>Catatan:</i> Selalu pasang SL &amp; perhatikan selisih harga tipis antar broker."
    )


def format_outcome_message(
    active: ActiveSignal,
    outcome: str,
    bar_time: pd.Timestamp,
) -> str:
    """Format a reply message when TP1, TP2, or SL is hit."""
    time_wib = bar_time.tz_convert(WIB_TZ).strftime("%d %b %Y %H:%M WIB")
    if outcome == "TP1_HIT":
        return (
            f"🎯 <b>TP 1 HIT ({active.direction} GOLD)</b>\n"
            f"Target TP 1 <code>{active.tp1:.2f}</code> tercapai pada <code>{time_wib}</code>.\n"
            f"<i>Saran: Amankan profit sebagian atau geser SL ke harga Entry (<code>{active.entry:.2f}</code>).</i>"
        )
    if outcome == "TP2_HIT":
        return (
            f"🏆 <b>TP 2 HIT — FULL TARGET ({active.direction} GOLD)</b>\n"
            f"Target TP 2 <code>{active.tp2:.2f}</code> tercapai pada <code>{time_wib}</code>."
        )
    return (
        f"🛑 <b>SL HIT ({active.direction} GOLD)</b>\n"
        f"Stop Loss <code>{active.sl:.2f}</code> tersentuh pada <code>{time_wib}</code>.\n"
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
