"""Twelve Data REST client for OHLC candles on Linux/Windows."""

import time
from typing import Optional

import pandas as pd
import requests

TWELVEDATA_URL = "https://api.twelvedata.com/time_series"


class MarketDataError(RuntimeError):
    """Raised when Twelve Data returns an API or transport error."""


def fetch_candles(
    symbol: str,
    interval: str,
    api_key: str,
    outputsize: int = 250,
    timeout: int = 15,
    retries: int = 2,
) -> pd.DataFrame:
    """Fetch OHLC candles sorted oldest -> newest with UTC-naive datetime index."""
    if not api_key:
        raise MarketDataError("TWELVEDATA_API_KEY belum diisi.")

    params = {
        "symbol": symbol,
        "interval": interval,
        "outputsize": outputsize,
        "timezone": "UTC",
        "format": "JSON",
        "apikey": api_key,
    }

    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(TWELVEDATA_URL, params=params, timeout=timeout)
            resp.raise_for_status()
            payload = resp.json()
            break
        except (requests.RequestException, ValueError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
    else:
        raise MarketDataError(f"Gagal mengambil data {symbol} {interval}: {last_err}")

    if payload.get("status") == "error":
        raise MarketDataError(
            f"Twelve Data error ({interval}): {payload.get('message', 'unknown error')}"
        )

    values = payload.get("values")
    if not values:
        raise MarketDataError(f"Data candle kosong untuk {symbol} {interval}.")

    df = pd.DataFrame(values)
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="raise")

    df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
    df = df.sort_values("datetime").reset_index(drop=True)
    return df[["datetime", "open", "high", "low", "close"]]
