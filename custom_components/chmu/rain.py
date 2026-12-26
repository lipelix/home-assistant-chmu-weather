"""Rain totals built from the 10 minute precipitation rows.

A `SRA10M` row is the amount that fell in the 10 minutes ending at its
timestamp. It is not a running total. That was settled on wet months against
ČHMÚ's own hourly totals (`SRA1H`) for station 11450: over November and July
2026, 1464 hours, the sum of the six rows stamped HH:10 to HH+1:00 equals the
hourly total stamped HH+1:00 every single time. Reading the stamp as the start
of the interval instead gets 65 of those hours wrong.

So the last row of an hour carries the next hour's stamp, and the last row of
a UTC day sits at 00:00 in the following day's file.

Kept free of Home Assistant imports for the same reason as statistics.py.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .statistics import as_float, hour_start, parse_row_timestamp

ROW_INTERVAL = timedelta(minutes=10)
HOUR = timedelta(hours=1)


def _amounts(rows: list[Any]) -> Iterator[tuple[datetime, float]]:
    """Yield (start of the interval, mm) for every usable row."""
    for row in rows:
        if len(row) < 2:
            continue
        measured_at = parse_row_timestamp(row[0])
        amount = as_float(row[1])
        if measured_at is not None and amount is not None:
            yield measured_at - ROW_INTERVAL, amount


def hourly_rain(rows: list[Any]) -> dict[datetime, float]:
    """Sum 10 minute rows into the hours the rain fell in."""
    hours: dict[datetime, float] = {}
    for started_at, amount in _amounts(rows):
        hour = hour_start(started_at)
        hours[hour] = hours.get(hour, 0.0) + amount
    # The rows are tenths of a millimetre; summing them as floats is not.
    return {hour: round(amount, 1) for hour, amount in hours.items()}


def hourly_rain_from_totals(rows: list[Any]) -> dict[datetime, float]:
    """Read ready-made hourly totals (`SRA1H`), stamped at the hour's end."""
    hours: dict[datetime, float] = {}
    for row in rows:
        if len(row) < 2:
            continue
        measured_at = parse_row_timestamp(row[0])
        amount = as_float(row[1])
        if measured_at is not None and amount is not None:
            hours[hour_start(measured_at) - HOUR] = amount
    return hours


def complete_hours(rows: list[Any]) -> dict[datetime, float]:
    """Sum rows into hours, leaving out the one the oldest row cuts in half.

    A day's file opens with the 00:00 row, which belongs to the hour before.
    Its other five rows are in the previous file, so counting that hour from
    here would replace a correct total with a sixth of it.
    """
    stamps = [stamp for row in rows if row and (stamp := parse_row_timestamp(row[0]))]
    if not stamps:
        return {}
    covered_from = min(stamps) - ROW_INTERVAL
    return {hour: mm for hour, mm in hourly_rain(rows).items() if hour >= covered_from}


def rain_today(rows: list[Any], tz: tzinfo) -> float | None:
    """Return the rain since local midnight, or None without any usable row.

    "Today" is the local day of the newest row, not of the clock: ČHMÚ
    publishes an hour's rows only after the hour ends, so shortly after
    midnight the newest rows still describe yesterday.
    """
    amounts = [(start.astimezone(tz).date(), mm) for start, mm in _amounts(rows)]
    if not amounts:
        return None
    today = max(day for day, _ in amounts)
    return round(sum(mm for day, mm in amounts if day == today), 1)


def months_between(start: datetime, end: datetime) -> list[date]:
    """Return the first day of every UTC month touched by [start, end)."""
    months: list[date] = []
    month = start.astimezone(UTC).date().replace(day=1)
    last = (end.astimezone(UTC) - timedelta(microseconds=1)).date()
    while month <= last:
        months.append(month)
        month = (month + timedelta(days=32)).replace(day=1)
    return months


def running_total(
    hours: dict[datetime, float], base: float
) -> list[tuple[datetime, float, float]]:
    """Return (hour, mm, total so far) in order, continuing from base."""
    result = []
    total = base
    for hour, amount in sorted(hours.items()):
        total = round(total + amount, 1)
        result.append((hour, amount, total))
    return result
