"""Multi-timeframe XAU/USD signal strategy (H1 trend + M15 pullback entry)."""

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from indicators import adx, atr, ema, rsi


@dataclass(frozen=True)
class StrategyConfig:
    min_adx_h1: float = 20.0
    sl_atr_multiplier: float = 1.5
    min_sl_usd: float = 3.0
    tp1_rr: float = 1.5
    tp2_rr: float = 2.5
    max_spike_atr_ratio: float = 3.0
    max_chase_sl_ratio: float = 0.30
    pre_alert_atr_distance: float = 0.60


@dataclass(frozen=True)
class Signal:
    direction: str  # "BUY" or "SELL"
    symbol: str
    bar_time: pd.Timestamp
    entry: float
    max_entry_price: float
    sl: float
    tp1: float
    tp2: float
    sl_distance: float
    tp1_distance: float
    tp2_distance: float
    atr_m15: float
    adx_h1: float
    rsi_m15: float
    reason: str


@dataclass(frozen=True)
class PreAlert:
    direction: str
    symbol: str
    bar_time: pd.Timestamp
    current_price: float
    zone_price: float
    est_sl_distance: float
    atr_m15: float
    adx_h1: float
    rsi_m15: float


@dataclass(frozen=True)
class EvaluationResult:
    signal: Optional[Signal]
    bar_time: Optional[pd.Timestamp]
    reason: str
    pre_alert: Optional[PreAlert] = None


def calculate_dual_lots(
    balance_usd: float,
    risk_percent: float,
    sl_distance: float,
) -> tuple[float, float]:
    """Return (standard_lot, cent_lot) for Gold based on risk% of balance_usd.

    Standard (XAUUSD / XAUUSDm / XAUUSD.vx): 100 oz -> $100 per $1 move per 1.00 lot.
    Cent (XAUUSDc / XAUUSD.vxc): 1 oz USD-equivalent -> $1 per $1 move per 1.00 lot.
    """
    if balance_usd <= 0.0 or risk_percent <= 0.0 or sl_distance <= 0.0:
        return 0.01, 0.01
    risk_usd = balance_usd * (risk_percent / 100.0)
    lot_standard = max(0.01, round(risk_usd / (sl_distance * 100.0), 2))
    lot_cent = max(0.01, round(risk_usd / (sl_distance * 1.0), 2))
    return lot_standard, lot_cent


def _extract_snapshot(
    h1: pd.DataFrame,
    m15: pd.DataFrame,
    cfg: StrategyConfig,
) -> tuple[Optional[dict], Optional[pd.Timestamp], str]:
    """Compute and validate closed-bar H1/M15 indicators shared by signal and pre-alert."""
    if len(h1) < 210 or len(m15) < 60:
        return None, None, "Data candle belum cukup (butuh minimal 210 H1 & 60 M15)."

    h1_ema50 = float(ema(h1["close"], 50).iloc[-2])
    h1_ema200 = float(ema(h1["close"], 200).iloc[-2])
    h1_adx = float(adx(h1, 14).iloc[-2])
    h1_close = float(h1["close"].iloc[-2])

    bar = m15.iloc[-2]
    prev_bar = m15.iloc[-3]
    bar_time = pd.Timestamp(bar["datetime"])

    ema21 = float(ema(m15["close"], 21).iloc[-2])
    ema50 = float(ema(m15["close"], 50).iloc[-2])
    rsi_val = float(rsi(m15["close"], 14).iloc[-2])
    atr_val = float(atr(m15, 14).iloc[-2])

    if any(np.isnan(v) for v in (h1_ema50, h1_ema200, h1_adx, ema21, ema50, rsi_val, atr_val)):
        return None, bar_time, "Indikator masih NaN."
    if atr_val <= 0.0:
        return None, bar_time, "ATR tidak valid."
    if h1_adx < cfg.min_adx_h1:
        return None, bar_time, f"Pasar H1 sideways (ADX={h1_adx:.1f} < {cfg.min_adx_h1:.1f})."

    candle_range = float(bar["high"] - bar["low"])
    if candle_range > cfg.max_spike_atr_ratio * atr_val:
        return (
            None,
            bar_time,
            f"Candle M15 terlalu ekstrem/spike ({candle_range:.2f} > {cfg.max_spike_atr_ratio}x ATR).",
        )

    if h1_close > h1_ema50 > h1_ema200:
        direction = "BUY"
    elif h1_close < h1_ema50 < h1_ema200:
        direction = "SELL"
    else:
        return None, bar_time, "Tren H1 belum searah (EMA50/EMA200/Close belum selaras)."

    return (
        {
            "direction": direction,
            "bar": bar,
            "prev_bar": prev_bar,
            "bar_time": bar_time,
            "h1_adx": h1_adx,
            "ema21": ema21,
            "ema50": ema50,
            "rsi_val": rsi_val,
            "atr_val": atr_val,
        },
        bar_time,
        "",
    )


def evaluate_signal(
    h1: pd.DataFrame,
    m15: pd.DataFrame,
    symbol: str = "XAU/USD",
    config: Optional[StrategyConfig] = None,
) -> EvaluationResult:
    """Evaluate closed H1 and M15 candles (iloc[-2]) for signal or pre-alert."""
    cfg = config or StrategyConfig()
    snap, bar_time, err = _extract_snapshot(h1, m15, cfg)
    if snap is None:
        return EvaluationResult(signal=None, bar_time=bar_time, reason=err)

    direction = snap["direction"]
    bar = snap["bar"]
    prev_bar = snap["prev_bar"]
    ema21 = snap["ema21"]
    ema50 = snap["ema50"]
    rsi_val = snap["rsi_val"]
    atr_val = snap["atr_val"]
    h1_adx = snap["h1_adx"]

    close_p = float(bar["close"])
    open_p = float(bar["open"])
    min_body = 0.20 * atr_val

    if direction == "BUY":
        aligned_m15 = ema21 > ema50
        pulled_back = min(float(bar["low"]), float(prev_bar["low"])) <= ema21
        trigger = close_p > open_p and close_p > ema21 and (close_p - open_p) >= min_body
        healthy_rsi = 45.0 <= rsi_val <= 68.0
        approach_rsi = 42.0 <= rsi_val <= 68.0
    else:
        aligned_m15 = ema21 < ema50
        pulled_back = max(float(bar["high"]), float(prev_bar["high"])) >= ema21
        trigger = close_p < open_p and close_p < ema21 and (open_p - close_p) >= min_body
        healthy_rsi = 32.0 <= rsi_val <= 55.0
        approach_rsi = 32.0 <= rsi_val <= 58.0

    est_sl_distance = round(max(cfg.sl_atr_multiplier * atr_val, cfg.min_sl_usd), 2)

    if not (aligned_m15 and pulled_back and trigger and healthy_rsi):
        pre_alert: Optional[PreAlert] = None
        near_ema21 = abs(close_p - ema21) <= cfg.pre_alert_atr_distance * atr_val
        if aligned_m15 and approach_rsi and near_ema21:
            pre_alert = PreAlert(
                direction=direction,
                symbol=symbol,
                bar_time=bar_time,
                current_price=round(close_p, 2),
                zone_price=round(ema21, 2),
                est_sl_distance=est_sl_distance,
                atr_m15=round(atr_val, 2),
                adx_h1=round(h1_adx, 1),
                rsi_m15=round(rsi_val, 1),
            )
        return EvaluationResult(
            signal=None,
            bar_time=bar_time,
            reason=(
                f"Bias H1 {direction}, tunggu konfirmasi M15 "
                f"(aligned={aligned_m15}, pullback={pulled_back}, trigger={trigger}, RSI={rsi_val:.1f})."
            ),
            pre_alert=pre_alert,
        )

    sign = 1.0 if direction == "BUY" else -1.0
    entry = round(close_p, 2)
    sl_distance = est_sl_distance
    tp1_distance = round(cfg.tp1_rr * sl_distance, 2)
    tp2_distance = round(cfg.tp2_rr * sl_distance, 2)

    sl = round(entry - sign * sl_distance, 2)
    tp1 = round(entry + sign * tp1_distance, 2)
    tp2 = round(entry + sign * tp2_distance, 2)
    max_entry_price = round(entry + sign * cfg.max_chase_sl_ratio * sl_distance, 2)

    reason = (
        f"H1 trend {direction} kuat (ADX {h1_adx:.1f}) + "
        f"M15 pullback EMA21 & momentum searah (RSI {rsi_val:.1f})."
    )
    signal = Signal(
        direction=direction,
        symbol=symbol,
        bar_time=bar_time,
        entry=entry,
        max_entry_price=max_entry_price,
        sl=sl,
        tp1=tp1,
        tp2=tp2,
        sl_distance=sl_distance,
        tp1_distance=tp1_distance,
        tp2_distance=tp2_distance,
        atr_m15=round(atr_val, 2),
        adx_h1=round(h1_adx, 1),
        rsi_m15=round(rsi_val, 1),
        reason=reason,
    )
    return EvaluationResult(signal=signal, bar_time=bar_time, reason=reason)
