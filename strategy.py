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


@dataclass(frozen=True)
class Signal:
    direction: str  # "BUY" or "SELL"
    symbol: str
    bar_time: pd.Timestamp
    entry: float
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
class EvaluationResult:
    signal: Optional[Signal]
    bar_time: Optional[pd.Timestamp]
    reason: str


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


def evaluate_signal(
    h1: pd.DataFrame,
    m15: pd.DataFrame,
    symbol: str = "XAU/USD",
    config: Optional[StrategyConfig] = None,
) -> EvaluationResult:
    """Evaluate closed H1 and M15 candles (iloc[-2]) to avoid repainting."""
    cfg = config or StrategyConfig()

    if len(h1) < 210 or len(m15) < 60:
        return EvaluationResult(
            signal=None,
            bar_time=None,
            reason="Data candle belum cukup (butuh minimal 210 H1 & 60 M15).",
        )

    # Evaluate only the most recently closed bar on both timeframes.
    h1_ema50 = ema(h1["close"], 50).iloc[-2]
    h1_ema200 = ema(h1["close"], 200).iloc[-2]
    h1_adx = adx(h1, 14).iloc[-2]
    h1_close = float(h1["close"].iloc[-2])

    m15_ema21_s = ema(m15["close"], 21)
    m15_ema50_s = ema(m15["close"], 50)
    m15_rsi_s = rsi(m15["close"], 14)
    m15_atr_s = atr(m15, 14)

    bar = m15.iloc[-2]
    prev_bar = m15.iloc[-3]
    bar_time = pd.Timestamp(bar["datetime"])

    ema21 = float(m15_ema21_s.iloc[-2])
    ema50 = float(m15_ema50_s.iloc[-2])
    rsi_val = float(m15_rsi_s.iloc[-2])
    atr_val = float(m15_atr_s.iloc[-2])

    if any(np.isnan(v) for v in (h1_ema50, h1_ema200, h1_adx, ema21, ema50, rsi_val, atr_val)):
        return EvaluationResult(signal=None, bar_time=bar_time, reason="Indikator masih NaN.")

    if atr_val <= 0.0:
        return EvaluationResult(signal=None, bar_time=bar_time, reason="ATR tidak valid.")

    if float(h1_adx) < cfg.min_adx_h1:
        return EvaluationResult(
            signal=None,
            bar_time=bar_time,
            reason=f"Pasar H1 sideways (ADX={h1_adx:.1f} < {cfg.min_adx_h1:.1f}).",
        )

    candle_range = float(bar["high"] - bar["low"])
    if candle_range > cfg.max_spike_atr_ratio * atr_val:
        return EvaluationResult(
            signal=None,
            bar_time=bar_time,
            reason=f"Candle M15 terlalu ekstrem/spike ({candle_range:.2f} > {cfg.max_spike_atr_ratio}x ATR).",
        )

    direction: Optional[str] = None
    if h1_close > h1_ema50 > h1_ema200:
        direction = "BUY"
    elif h1_close < h1_ema50 < h1_ema200:
        direction = "SELL"
    else:
        return EvaluationResult(
            signal=None,
            bar_time=bar_time,
            reason="Tren H1 belum searah (EMA50/EMA200/Close belum selaras).",
        )

    close_p = float(bar["close"])
    open_p = float(bar["open"])
    min_body = 0.20 * atr_val

    if direction == "BUY":
        aligned_m15 = ema21 > ema50
        pulled_back = min(float(bar["low"]), float(prev_bar["low"])) <= ema21
        bullish_trigger = close_p > open_p and close_p > ema21 and (close_p - open_p) >= min_body
        healthy_rsi = 45.0 <= rsi_val <= 68.0
        if not (aligned_m15 and pulled_back and bullish_trigger and healthy_rsi):
            return EvaluationResult(
                signal=None,
                bar_time=bar_time,
                reason=(
                    f"Bias H1 BUY, tunggu konfirmasi M15 "
                    f"(aligned={aligned_m15}, pullback={pulled_back}, trigger={bullish_trigger}, RSI={rsi_val:.1f})."
                ),
            )
    else:
        aligned_m15 = ema21 < ema50
        pulled_back = max(float(bar["high"]), float(prev_bar["high"])) >= ema21
        bearish_trigger = close_p < open_p and close_p < ema21 and (open_p - close_p) >= min_body
        healthy_rsi = 32.0 <= rsi_val <= 55.0
        if not (aligned_m15 and pulled_back and bearish_trigger and healthy_rsi):
            return EvaluationResult(
                signal=None,
                bar_time=bar_time,
                reason=(
                    f"Bias H1 SELL, tunggu konfirmasi M15 "
                    f"(aligned={aligned_m15}, pullback={pulled_back}, trigger={bearish_trigger}, RSI={rsi_val:.1f})."
                ),
            )

    sign = 1.0 if direction == "BUY" else -1.0
    entry = round(close_p, 2)
    sl_distance = round(max(cfg.sl_atr_multiplier * atr_val, cfg.min_sl_usd), 2)
    tp1_distance = round(cfg.tp1_rr * sl_distance, 2)
    tp2_distance = round(cfg.tp2_rr * sl_distance, 2)

    sl = round(entry - sign * sl_distance, 2)
    tp1 = round(entry + sign * tp1_distance, 2)
    tp2 = round(entry + sign * tp2_distance, 2)

    reason = (
        f"H1 trend {direction} kuat (ADX {h1_adx:.1f}) + "
        f"M15 pullback EMA21 & momentum searah (RSI {rsi_val:.1f})."
    )
    signal = Signal(
        direction=direction,
        symbol=symbol,
        bar_time=bar_time,
        entry=entry,
        sl=sl,
        tp1=tp1,
        tp2=tp2,
        sl_distance=sl_distance,
        tp1_distance=tp1_distance,
        tp2_distance=tp2_distance,
        atr_m15=round(atr_val, 2),
        adx_h1=round(float(h1_adx), 1),
        rsi_m15=round(rsi_val, 1),
        reason=reason,
    )
    return EvaluationResult(signal=signal, bar_time=bar_time, reason=reason)
