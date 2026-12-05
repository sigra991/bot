"""Historical backtester mirroring live H1+M15 rules, Break-Even, and Daily Loss Guard."""

import argparse
from dataclasses import dataclass
from datetime import timedelta, timezone
import os
from pathlib import Path
import sys
from typing import Optional

import pandas as pd

from market_data import MarketDataError, fetch_candles
from strategy import StrategyConfig, evaluate_signal
from tracker import ActiveSignal, evaluate_bar_outcome, signal_to_active

WIB_TZ = timezone(timedelta(hours=7))


@dataclass(frozen=True)
class BacktestReport:
    total_signals: int
    pre_alerts: int
    tp1_hits: int
    tp2_hits: int
    be_hits: int
    sl_hits: int
    open_at_end: int
    winrate_tp1_pct: float
    winrate_tp2_pct: float
    profit_factor: float


def _in_session(ts_wib: pd.Timestamp, start_h: int, end_h: int) -> bool:
    if start_h == end_h:
        return True
    h = ts_wib.hour
    return (start_h <= h < end_h) if start_h < end_h else (h >= start_h or h < end_h)


def run_backtest(
    h1: pd.DataFrame,
    m15: pd.DataFrame,
    symbol: str = "XAU/USD",
    config: Optional[StrategyConfig] = None,
    cooldown_bars: int = 2,
    session_start_wib: int = 14,
    session_end_wib: int = 23,
    break_even_on_tp1: bool = True,
    max_sl_per_day: int = 2,
    pre_alert_cooldown_bars: int = 4,
) -> BacktestReport:
    """Simulate the live bot chronologically without look-ahead bias."""
    cfg = config or StrategyConfig()
    active: Optional[ActiveSignal] = None
    bars_since_signal = cooldown_bars + 1
    bars_since_pre_alert = pre_alert_cooldown_bars + 1

    total_signals = 0
    pre_alerts = 0
    tp1_hits = 0
    tp2_hits = 0
    be_hits = 0
    sl_hits = 0
    gross_profit_r = 0.0
    gross_loss_r = 0.0
    sl_by_day: dict = {}

    for i in range(60, len(m15) - 1):
        bar = m15.iloc[i]
        bar_time = pd.Timestamp(bar["datetime"])
        bar_iso = bar_time.isoformat()
        day_key = bar_time.tz_convert(WIB_TZ).date()

        if active is not None:
            had_tp1 = active.status == "TP1_HIT"
            outcome, updated = evaluate_bar_outcome(
                active=active,
                bar_high=float(bar["high"]),
                bar_low=float(bar["low"]),
                bar_time_iso=bar_iso,
                break_even_on_tp1=break_even_on_tp1,
            )
            active = updated
            if outcome == "TP1_HIT":
                tp1_hits += 1
            elif outcome == "TP2_HIT":
                if not had_tp1:
                    tp1_hits += 1
                tp2_hits += 1
                gross_profit_r += 0.5 * cfg.tp1_rr + 0.5 * cfg.tp2_rr
            elif outcome == "BE_HIT":
                be_hits += 1
                gross_profit_r += 0.5 * cfg.tp1_rr
            elif outcome == "SL_HIT":
                sl_hits += 1
                sl_by_day[day_key] = sl_by_day.get(day_key, 0) + 1
                if had_tp1:
                    gross_profit_r += 0.5 * cfg.tp1_rr
                    gross_loss_r += 0.5 * 1.0
                else:
                    gross_loss_r += 1.0

        bars_since_signal += 1
        bars_since_pre_alert += 1

        if active is not None or bars_since_signal <= cooldown_bars:
            continue
        if max_sl_per_day > 0 and sl_by_day.get(day_key, 0) >= max_sl_per_day:
            continue
        if not _in_session(bar_time.tz_convert(WIB_TZ), session_start_wib, session_end_wib):
            continue

        h1_slice = h1[h1["datetime"] <= bar_time].tail(250)
        m15_slice = m15.iloc[max(0, i - 118) : i + 2]
        result = evaluate_signal(h1=h1_slice, m15=m15_slice, symbol=symbol, config=cfg)

        if result.signal is not None:
            active = signal_to_active(result.signal)
            total_signals += 1
            bars_since_signal = 0
        elif result.pre_alert is not None and bars_since_pre_alert > pre_alert_cooldown_bars:
            pre_alerts += 1
            bars_since_pre_alert = 0

    closed_trades = total_signals - (1 if active is not None else 0)
    winrate_tp1 = (tp1_hits / closed_trades * 100.0) if closed_trades > 0 else 0.0
    winrate_tp2 = (tp2_hits / closed_trades * 100.0) if closed_trades > 0 else 0.0
    profit_factor = (
        gross_profit_r / gross_loss_r
        if gross_loss_r > 0
        else (gross_profit_r if gross_profit_r > 0 else 0.0)
    )

    return BacktestReport(
        total_signals=total_signals,
        pre_alerts=pre_alerts,
        tp1_hits=tp1_hits,
        tp2_hits=tp2_hits,
        be_hits=be_hits,
        sl_hits=sl_hits,
        open_at_end=1 if active is not None else 0,
        winrate_tp1_pct=round(winrate_tp1, 1),
        winrate_tp2_pct=round(winrate_tp2, 1),
        profit_factor=round(profit_factor, 2),
    )


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Backtest strategi Gold H1+M15")
    parser.add_argument("--bars-h1", type=int, default=1500, help="Jumlah candle H1 (maks 5000).")
    parser.add_argument("--bars-m15", type=int, default=4500, help="Jumlah candle M15 (maks 5000).")
    args = parser.parse_args()

    _load_env(Path(__file__).resolve().parent / ".env")
    api_key = os.getenv("TWELVEDATA_API_KEY", "").strip()
    symbol = os.getenv("SYMBOL", "XAU/USD").strip()
    session_start = int(os.getenv("SESSION_START_WIB", "14"))
    session_end = int(os.getenv("SESSION_END_WIB", "23"))
    cooldown = int(os.getenv("COOLDOWN_BARS_M15", "2"))
    pre_alert_cd = int(os.getenv("PRE_ALERT_COOLDOWN_BARS", "4"))
    max_sl = int(os.getenv("MAX_SL_PER_DAY", "2"))
    be_tp1 = os.getenv("TRACK_BREAK_EVEN_ON_TP1", "true").strip().lower() in ("1", "true", "yes", "on")

    cfg = StrategyConfig(
        min_adx_h1=float(os.getenv("MIN_ADX_H1", "20")),
        sl_atr_multiplier=float(os.getenv("SL_ATR_MULTIPLIER", "1.5")),
        min_sl_usd=float(os.getenv("MIN_SL_USD", "3.0")),
        tp1_rr=float(os.getenv("TP1_RR", "1.5")),
        tp2_rr=float(os.getenv("TP2_RR", "2.5")),
    )

    try:
        h1 = fetch_candles(symbol=symbol, interval="1h", api_key=api_key, outputsize=args.bars_h1)
        m15 = fetch_candles(symbol=symbol, interval="15min", api_key=api_key, outputsize=args.bars_m15)
    except MarketDataError as exc:
        print(f"Gagal ambil data backtest: {exc}", file=sys.stderr)
        return 1

    report = run_backtest(
        h1=h1,
        m15=m15,
        symbol=symbol,
        config=cfg,
        cooldown_bars=cooldown,
        session_start_wib=session_start,
        session_end_wib=session_end,
        break_even_on_tp1=be_tp1,
        max_sl_per_day=max_sl,
        pre_alert_cooldown_bars=pre_alert_cd,
    )
    print(f"=== Hasil Backtest {symbol} (Sesi {session_start:02d}-{session_end:02d} WIB | H1: {len(h1)} | M15: {len(m15)}) ===")
    print(f"Periode M15   : {m15['datetime'].iloc[0]} s/d {m15['datetime'].iloc[-1]}")
    print(f"Total Sinyal  : {report.total_signals} (masih terbuka: {report.open_at_end}) | Pre-Alert: {report.pre_alerts}")
    print(f"TP 1 Hit      : {report.tp1_hits} ({report.winrate_tp1_pct:.1f}%)")
    print(f"TP 2 Hit      : {report.tp2_hits} ({report.winrate_tp2_pct:.1f}%)")
    print(f"Break-Even    : {report.be_hits}")
    print(f"SL Hit        : {report.sl_hits}")
    print(f"Profit Factor : {report.profit_factor:.2f} (simulasi 50% TP1 + 50% TP2)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
