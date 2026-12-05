"""Signal outcome tracker (OPEN -> TP1_HIT -> TP2_HIT / BE_HIT / SL_HIT)."""

from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
from typing import Optional

from strategy import Signal


@dataclass(frozen=True)
class ActiveSignal:
    direction: str
    symbol: str
    bar_time_iso: str
    entry: float
    sl: float
    tp1: float
    tp2: float
    message_id: Optional[int] = None
    status: str = "OPEN"  # OPEN or TP1_HIT


def signal_to_active(signal: Signal, message_id: Optional[int] = None) -> ActiveSignal:
    return ActiveSignal(
        direction=signal.direction,
        symbol=signal.symbol,
        bar_time_iso=signal.bar_time.isoformat(),
        entry=signal.entry,
        sl=signal.sl,
        tp1=signal.tp1,
        tp2=signal.tp2,
        message_id=message_id,
        status="OPEN",
    )


def load_active_signal(path: Path) -> Optional[ActiveSignal]:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ActiveSignal(**data)
    except (ValueError, TypeError, OSError):
        return None


def save_active_signal(path: Path, active: Optional[ActiveSignal]) -> None:
    if active is None:
        if path.exists():
            path.unlink()
        return
    path.write_text(json.dumps(asdict(active), indent=2), encoding="utf-8")


def evaluate_bar_outcome(
    active: ActiveSignal,
    bar_high: float,
    bar_low: float,
    bar_time_iso: str,
    break_even_on_tp1: bool = True,
) -> tuple[Optional[str], Optional[ActiveSignal]]:
    """Evaluate a closed candle against an active signal (conservative SL-first rule)."""
    if bar_time_iso <= active.bar_time_iso:
        return None, active

    if active.direction == "BUY":
        sl_hit = bar_low <= active.sl
        tp1_hit = bar_high >= active.tp1
        tp2_hit = bar_high >= active.tp2
    else:
        sl_hit = bar_high >= active.sl
        tp1_hit = bar_low <= active.tp1
        tp2_hit = bar_low <= active.tp2

    if sl_hit:
        is_be = active.status == "TP1_HIT" and abs(active.sl - active.entry) < 1e-6
        return ("BE_HIT" if is_be else "SL_HIT"), None
    if tp2_hit:
        return "TP2_HIT", None
    if tp1_hit and active.status == "OPEN":
        new_sl = active.entry if break_even_on_tp1 else active.sl
        return "TP1_HIT", replace(active, status="TP1_HIT", sl=new_sl)
    return None, active
