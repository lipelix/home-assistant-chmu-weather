"""Past rainfall from ČHMÚ's open data archive.

The live feed keeps a few days. Older rain is under `recent/data`, about a year
back: one file per station and finished month, and one per day until the month
is rolled up.

A finished month is read from the hourly file, which holds ready-made totals
and is less than half the size of the 10 minute one. That needs a check that
all its hours are there: stations measuring nothing but precipitation have no
hourly files at all, and since 2026-12-09 the daily hourly files stop at 11:00,
so nothing says a month cannot come out short too. Single days are always read
from the 10 minute files, which are complete.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

import requests

from .const import API_BASE_URL, API_NOW_PATH, API_RECENT_PATH
from .rain import hourly_rain, hourly_rain_from_totals

_LOGGER = logging.getLogger(__name__)


class RainArchive:
    """Collects one station's past rain, month by month.

    Months are loaded one call at a time so the caller can spread the downloads
    out, and stay loaded, so a retry after a failure repeats only what failed.
    """

    def __init__(self, wsi: str, session: requests.Session) -> None:
        """Start with nothing loaded."""
        self._wsi = wsi
        self._session = session
        self._loaded: set[date] = set()
        self._totals: dict[datetime, float] = {}
        self._rows: list[list[Any]] = []

    def load_month(self, month: date, start: datetime, end: datetime) -> None:
        """Load what one month holds of [start, end).

        Raises when ČHMÚ cannot be reached.
        """
        if month in self._loaded:
            return
        today = datetime.now(UTC).date()
        if month >= today.replace(day=1) or not self._load_whole(month):
            # The day after the last one too: it opens with that day's last row.
            day = max(month, start.date())
            while day.month == month.month and day < today and day <= end.date():
                self._load_day(day)
                day += timedelta(days=1)
        self._loaded.add(month)

    def hours(self, start: datetime, end: datetime) -> dict[datetime, float]:
        """Return the loaded hours in [start, end)."""
        merged = {**hourly_rain(self._rows), **self._totals}
        return {hour: mm for hour, mm in merged.items() if start <= hour < end}

    def _load_whole(self, month: date) -> bool:
        """Load a finished month, unless it is not rolled up yet."""
        name = f"{self._wsi}-{month:%Y%m}.json"
        next_month = (month + timedelta(days=32)).replace(day=1)

        totals = self._fetch(f"{API_RECENT_PATH}/1hour/{month:%m}/1h-{name}", "SRA1H")
        if totals and len(totals) >= (next_month - month).days * 24:
            self._totals.update(hourly_rain_from_totals(totals))
            return True

        rows = self._fetch(f"{API_RECENT_PATH}/10min/{month:%m}/10m-{name}", "SRA10M")
        self._rows.extend(rows or [])
        return bool(rows)

    def _load_day(self, day: date) -> None:
        """Load one day of a month that is not rolled up yet."""
        name = f"10m-{self._wsi}-{day:%Y%m%d}.json"
        # The newest days reach the archive with a delay of a day or two.
        rows = self._fetch(f"{API_RECENT_PATH}/10min/{name}", "SRA10M") or (
            self._fetch(f"{API_NOW_PATH}/{name}", "SRA10M")
        )
        if rows:
            self._rows.extend(rows)
        else:
            _LOGGER.debug("No archived rain for station %s on %s", self._wsi, day)

    def _fetch(self, path: str, element: str) -> list[list[Any]] | None:
        """Return [timestamp, value] rows of one element, None without a file."""
        url = f"{API_BASE_URL}{path}"
        _LOGGER.debug("Fetching archived rain from: %s", url)
        response = self._session.get(url, timeout=60)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        values = response.json()["data"]["data"]["values"]
        return [
            [row[2], row[3]]
            for row in values
            if len(row) >= 4 and row[0] == self._wsi and row[1] == element
        ]
