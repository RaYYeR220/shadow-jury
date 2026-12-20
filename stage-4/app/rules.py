"""The arithmetic of exposures: fix-by days and weights (spec §9, §11)."""
from __future__ import annotations

EXPLOITED_FACTOR = 10
OVERDUE_FACTOR = 5
FIX_BANDS = ((90, 7), (70, 30), (40, 90), (0, 180))


def fix_by(opened_day: int, severity: int) -> int:
    """The fix-by day of an exposure opened on `opened_day` (§9)."""
    for floor, days in FIX_BANDS:
        if severity >= floor:
            return opened_day + days
    raise ValueError(severity)


def weight(criticality: int, severity: int, exploited_day: int | None, fix_by_day: int,
           day: int) -> int:
    """An open exposure's weight on `day` (§11)."""
    w = criticality * severity
    if exploited_day is not None and exploited_day <= day:
        w *= EXPLOITED_FACTOR
    if day > fix_by_day:
        w *= OVERDUE_FACTOR
    return w
