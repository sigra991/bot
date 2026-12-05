"""Unit tests for H1+M15 strategy, pre-alerts, Auto Break-Even, daily loss guard, and backtest."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from backtest import run_backtest
from main import (
    get_daily_sl_count,
    increment_daily_sl_count,
    is_forex_market_open_wib,
    is_within_session,
    run_check,
    seconds_until_next_m15_close,
)
from news_filter import check_high_impact_usd_news
from notifier import format_outcome_message, format_pre_alert_message, format_signal_message
from strategy import StrategyConfig, calculate_dual_lots, evaluate_signal
from tracker import ActiveSignal, evaluate_bar_outcome


def make_trending_candles(
    count: int,
    start_price: float,
    step: float,
    freq: str,
    spread: float = 1.5,
) -> pd.DataFrame:
    """Generate steady trending OHLC candles with small realistic wicks."""
    start_dt = pd.Timestamp("2026-12-01 00:00:00+00:00")
    times = pd.date_range(start=start_dt, periods=count, freq=freq)
    rows = []
    price = start_price
    for i, ts in enumerate(times):
        bar_step = -0.65 * step if i % 3 == 2 else step
        open_p = price
        close_p = price + bar_step
        high_p = max(open_p, close_p) + spread * 0.5
        low_p = min(open_p, close_p) - spread * 0.5
        rows.append(
            {
                "datetime": ts,
                "open": round(open_p, 2),
                "high": round(high_p, 2),
                "low": round(low_p, 2),
                "close": round(close_p, 2),
            }
        )
        price = close_p
    return pd.DataFrame(rows)


class TestGoldStrategy(unittest.TestCase):
    def test_buy_signal_max_entry_and_dual_lot_formatting(self):
        h1 = make_trending_candles(240, start_price=2450.0, step=0.8, freq="1h", spread=2.5)
        m15 = make_trending_candles(90, start_price=2580.0, step=0.4, freq="15min", spread=1.5)

        for idx in (-5, -4, -3):
            prev_close = float(m15["close"].iloc[idx - 1])
            m15.loc[m15.index[idx], "open"] = round(prev_close, 2)
            m15.loc[m15.index[idx], "close"] = round(prev_close - 0.7, 2)
            m15.loc[m15.index[idx], "high"] = round(prev_close + 0.3, 2)
            m15.loc[m15.index[idx], "low"] = round(prev_close - 1.1, 2)

        ema21_approx = float(m15["close"].ewm(span=21, adjust=False).mean().iloc[-3])
        m15.loc[m15.index[-3], "low"] = round(ema21_approx - 0.8, 2)
        m15.loc[m15.index[-2], "open"] = round(ema21_approx - 0.2, 2)
        m15.loc[m15.index[-2], "low"] = round(ema21_approx - 0.6, 2)
        m15.loc[m15.index[-2], "close"] = round(ema21_approx + 0.9, 2)
        m15.loc[m15.index[-2], "high"] = round(ema21_approx + 1.2, 2)

        res = evaluate_signal(h1=h1, m15=m15, symbol="XAU/USD")
        self.assertIsNotNone(res.signal, msg=res.reason)
        sig = res.signal
        self.assertEqual(sig.direction, "BUY")
        self.assertLess(sig.sl, sig.entry)
        self.assertGreater(sig.max_entry_price, sig.entry)
        self.assertLess(sig.max_entry_price, sig.tp1)

        lot_std, lot_cent = calculate_dual_lots(1000.0, 1.0, 5.0)
        self.assertEqual(lot_std, 0.02)
        self.assertEqual(lot_cent, 2.0)

        text = format_signal_message(sig, lot_std, lot_cent, 1000.0, 1.0)
        self.assertIn("Maks kejar", text)
        self.assertIn("Akun Standard", text)
        self.assertIn("Akun Cent", text)
        self.assertIn("<code>0.02</code> lot", text)
        self.assertIn("<code>2.00</code> lot", text)

    def test_pre_alert_triggers_near_ema21_without_trigger(self):
        h1 = make_trending_candles(240, start_price=2450.0, step=0.8, freq="1h", spread=2.5)
        m15 = make_trending_candles(90, start_price=2580.0, step=0.4, freq="15min", spread=1.5)

        for idx in (-5, -4, -3):
            prev_close = float(m15["close"].iloc[idx - 1])
            m15.loc[m15.index[idx], "open"] = round(prev_close, 2)
            m15.loc[m15.index[idx], "close"] = round(prev_close - 0.7, 2)
            m15.loc[m15.index[idx], "high"] = round(prev_close + 0.3, 2)
            m15.loc[m15.index[idx], "low"] = round(prev_close - 1.1, 2)

        # Bearish close near EMA21 (approaching pullback zone, not yet bouncing up).
        ema21_approx = float(m15["close"].ewm(span=21, adjust=False).mean().iloc[-3])
        m15.loc[m15.index[-2], "open"] = round(ema21_approx + 0.6, 2)
        m15.loc[m15.index[-2], "high"] = round(ema21_approx + 0.8, 2)
        m15.loc[m15.index[-2], "close"] = round(ema21_approx + 0.2, 2)
        m15.loc[m15.index[-2], "low"] = round(ema21_approx + 0.1, 2)

        res = evaluate_signal(h1=h1, m15=m15, symbol="XAU/USD")
        self.assertIsNone(res.signal)
        self.assertIsNotNone(res.pre_alert)
        pre_msg = format_pre_alert_message(res.pre_alert, 0.02, 2.0, 1000.0, 1.0)
        self.assertIn("SIAP-SIAP BUY", pre_msg)

    def test_sell_signal_on_h1_downtrend_and_m15_pullback(self):
        h1 = make_trending_candles(240, start_price=2750.0, step=-0.8, freq="1h", spread=2.5)
        m15 = make_trending_candles(90, start_price=2640.0, step=-0.4, freq="15min", spread=1.5)

        for idx in (-5, -4, -3):
            prev_close = float(m15["close"].iloc[idx - 1])
            m15.loc[m15.index[idx], "open"] = round(prev_close, 2)
            m15.loc[m15.index[idx], "close"] = round(prev_close + 0.7, 2)
            m15.loc[m15.index[idx], "low"] = round(prev_close - 0.3, 2)
            m15.loc[m15.index[idx], "high"] = round(prev_close + 1.1, 2)

        ema21_approx = float(m15["close"].ewm(span=21, adjust=False).mean().iloc[-3])
        m15.loc[m15.index[-3], "high"] = round(ema21_approx + 0.8, 2)
        m15.loc[m15.index[-2], "open"] = round(ema21_approx + 0.2, 2)
        m15.loc[m15.index[-2], "high"] = round(ema21_approx + 0.6, 2)
        m15.loc[m15.index[-2], "close"] = round(ema21_approx - 0.9, 2)
        m15.loc[m15.index[-2], "low"] = round(ema21_approx - 1.2, 2)

        res = evaluate_signal(h1=h1, m15=m15, symbol="XAU/USD")
        self.assertIsNotNone(res.signal, msg=res.reason)
        self.assertEqual(res.signal.direction, "SELL")
        self.assertLess(res.signal.max_entry_price, res.signal.entry)

    def test_rejects_sideways_h1_market_and_misaligned_and_spike(self):
        start_dt = pd.Timestamp("2026-12-01 00:00:00+00:00")
        times = pd.date_range(start=start_dt, periods=240, freq="1h")
        closes = 2600.0 + np.sin(np.arange(240) * 0.5) * 2.0
        h1_flat = pd.DataFrame(
            {
                "datetime": times,
                "open": closes - 0.3,
                "high": closes + 1.2,
                "low": closes - 1.2,
                "close": closes,
            }
        )
        m15_up = make_trending_candles(90, start_price=2590.0, step=0.4, freq="15min", spread=1.5)
        self.assertIsNone(evaluate_signal(h1=h1_flat, m15=m15_up, config=StrategyConfig(min_adx_h1=20.0)).signal)

        h1_up = make_trending_candles(240, start_price=2450.0, step=0.8, freq="1h", spread=2.5)
        m15_down = make_trending_candles(90, start_price=2640.0, step=-0.55, freq="15min", spread=2.0)
        self.assertIsNone(evaluate_signal(h1=h1_up, m15=m15_down).signal)

        m15_spike = make_trending_candles(90, start_price=2580.0, step=0.55, freq="15min", spread=2.0)
        m15_spike.loc[m15_spike.index[-2], "high"] = float(m15_spike["low"].iloc[-2]) + 30.0
        spike_res = evaluate_signal(h1=h1_up, m15=m15_spike)
        self.assertIsNone(spike_res.signal)
        self.assertIn("ekstrem", spike_res.reason)

    def test_news_filter_blocks_usd_high_impact_window(self):
        events = [
            {
                "title": "Non-Farm Employment Change",
                "country": "USD",
                "impact": "High",
                "date": "2026-12-04T08:30:00-05:00",
            },
            {
                "title": "Minor EUR Speech",
                "country": "EUR",
                "impact": "Low",
                "date": "2026-12-04T15:00:00+00:00",
            },
        ]
        near_nfp = datetime(2026, 12, 4, 13, 0, tzinfo=timezone.utc)
        blocked, title = check_high_impact_usd_news(events, near_nfp, pause_minutes=45)
        self.assertTrue(blocked)
        self.assertEqual(title, "Non-Farm Employment Change")

        far_from_nfp = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
        blocked2, _ = check_high_impact_usd_news(events, far_from_nfp, pause_minutes=45)
        self.assertFalse(blocked2)

    def test_tracker_break_even_and_conservative_sl_first(self):
        sig = ActiveSignal(
            direction="BUY",
            symbol="XAU/USD",
            bar_time_iso="2026-12-04T10:00:00+00:00",
            entry=2650.0,
            sl=2645.0,
            tp1=2657.5,
            tp2=2662.5,
            message_id=99,
            status="OPEN",
        )
        # TP1 hit moves SL to entry (2650.0) when break_even_on_tp1=True
        outcome1, updated1 = evaluate_bar_outcome(
            sig, 2658.0, 2649.0, "2026-12-04T10:15:00+00:00", break_even_on_tp1=True
        )
        self.assertEqual(outcome1, "TP1_HIT")
        self.assertEqual(updated1.status, "TP1_HIT")
        self.assertEqual(updated1.sl, 2650.0)

        # Returning to 2650.0 after TP1 triggers BE_HIT, not full SL_HIT
        outcome_be, updated_be = evaluate_bar_outcome(
            updated1, 2655.0, 2649.8, "2026-12-04T10:30:00+00:00", break_even_on_tp1=True
        )
        self.assertEqual(outcome_be, "BE_HIT")
        self.assertIsNone(updated_be)
        self.assertIn(
            "BREAK-EVEN",
            format_outcome_message(updated1, outcome_be, pd.Timestamp("2026-12-04T10:30:00+00:00")),
        )

        # Conservative SL-first when both SL and TP2 touched on same candle while OPEN
        outcome_sl, updated_sl = evaluate_bar_outcome(
            sig, 2665.0, 2644.0, "2026-12-04T10:15:00+00:00", break_even_on_tp1=True
        )
        self.assertEqual(outcome_sl, "SL_HIT")
        self.assertIsNone(updated_sl)

    def test_daily_sl_counter_resets_on_new_day(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "daily_state.json"
            self.assertEqual(get_daily_sl_count(state_file, "2026-12-04"), 0)
            self.assertEqual(increment_daily_sl_count(state_file, "2026-12-04"), 1)
            self.assertEqual(increment_daily_sl_count(state_file, "2026-12-04"), 2)
            self.assertEqual(get_daily_sl_count(state_file, "2026-12-04"), 2)
            self.assertEqual(get_daily_sl_count(state_file, "2026-12-05"), 0)

    def test_backtest_runs_on_synthetic_data(self):
        h1 = make_trending_candles(240, start_price=2450.0, step=0.8, freq="1h", spread=2.5)
        m15 = make_trending_candles(180, start_price=2560.0, step=0.4, freq="15min", spread=1.5)
        report = run_backtest(h1=h1, m15=m15, session_start_wib=0, session_end_wib=0)
        self.assertGreaterEqual(report.total_signals, 0)

    def test_session_and_schedule_helpers(self):
        wib = timezone(timedelta(hours=7))
        fri_evening = datetime(2026, 12, 4, 19, 0, tzinfo=wib)
        self.assertTrue(is_forex_market_open_wib(fri_evening))
        self.assertTrue(is_within_session(fri_evening, 14, 23))

        sun_afternoon = datetime(2026, 12, 6, 15, 0, tzinfo=wib)
        self.assertFalse(is_forex_market_open_wib(sun_afternoon))

        now_utc = datetime(2026, 12, 4, 12, 7, 20, tzinfo=timezone.utc)
        self.assertAlmostEqual(seconds_until_next_m15_close(now_utc, buffer_seconds=95), 555.0)

    def test_run_check_retries_when_new_m15_bar_lags(self):
        h1 = make_trending_candles(240, start_price=2450.0, step=0.8, freq="1h", spread=2.5)
        m15_old = make_trending_candles(90, start_price=2580.0, step=0.4, freq="15min", spread=1.5)
        m15_new = make_trending_candles(91, start_price=2580.0, step=0.4, freq="15min", spread=1.5)
        stale_bar_time = m15_old.iloc[-2]["datetime"]

        with (
            patch("main.time.sleep") as mock_sleep,
            patch("main.fetch_candles", side_effect=[m15_old, m15_new, h1]) as mock_fetch,
        ):
            new_bar_time, _, _ = run_check(
                symbol="XAU/USD",
                api_key="k",
                bot_token="t",
                chat_id="c",
                cfg=StrategyConfig(),
                last_bar_time=stale_bar_time,
                bars_since_last_signal=5,
                cooldown_bars=2,
                balance_usd=1000.0,
                risk_percent=1.0,
                news_filter_enabled=False,
                news_pause_minutes=45,
                track_outcomes=False,
                pre_alert_enabled=False,
                dry_run=True,
            )

        mock_sleep.assert_called_once_with(30)
        self.assertEqual(mock_fetch.call_count, 3)
        self.assertGreater(new_bar_time, stale_bar_time)


if __name__ == "__main__":
    unittest.main()
