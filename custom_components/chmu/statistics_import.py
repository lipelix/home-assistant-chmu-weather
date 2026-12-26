"""Hand the hourly statistics built from a ČHMÚ batch to the recorder.

Split from statistics.py so the aggregation stays importable without Home
Assistant. Everything here needs the recorder, which the manifest names as an
after_dependency rather than a dependency: statistics are worth having but the
measured sensors are the point, and an installation that deliberately runs
without a recorder must still get them.
"""

import logging
from datetime import UTC, datetime
from typing import Any, cast

from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance

from .api import new_session, station_id_to_wsi
from .const import DOMAIN
from .rain import HOUR, complete_hours, months_between, running_total
from .rain_archive import RainArchive
from .statistics import (
    STATISTIC_ELEMENTS,
    HourlyStatistic,
    build_hourly_statistics,
    hours_covered,
    newest_hour,
    statistic_id,
)

_LOGGER = logging.getLogger(__name__)

# The live feed covers two days, so the newest stored hour before it is within
# the last 48 stored rows; the rest is margin.
STORED_ROWS_TO_CHECK = 100

# One attempt per poll, so about two hours.
MAX_BACKFILL_ATTEMPTS = 12

# mean_type and unit_class replaced has_mean in recent cores and become
# mandatory in 2026.11, but a HACS install may still be running a core that
# knows neither and rejects the unknown keys. Detected once, here.
try:
    from homeassistant.components.recorder.models import StatisticMeanType

    _CIRCULAR_MEAN = StatisticMeanType.CIRCULAR
    _ARITHMETIC_MEAN = StatisticMeanType.ARITHMETIC
except ImportError:  # pragma: no cover - only reached on an older core
    StatisticMeanType = None
    _CIRCULAR_MEAN = None
    _ARITHMETIC_MEAN = None


class StatisticsImporter:
    """Write one station's hourly statistics into the recorder.

    ČHMÚ republishes the same rows for as long as an hour, so the same hour is
    offered again on every poll. That is intentional and cheap: the recorder
    replaces a row with the same statistic id and start, so an hour that is
    still filling up ends up complete, and nothing is counted twice.
    """

    def __init__(self, hass: HomeAssistant, station_id: str, station_name: str) -> None:
        """Remember the station these statistics belong to."""
        self._hass = hass
        self._station_id = station_id
        self._station_name = station_name
        # The oldest hour still worth writing. None until the first import, so
        # a restart backfills every hour the published file still carries.
        self._imported_from: datetime | None = None
        self._warned_about_recorder = False

    def async_import(self, data: dict) -> None:
        """Import the hours held by one poll's data. Must not raise.

        Called from the coordinator's update, so a statistics problem has to
        cost the statistics only: the measured sensors are what the integration
        is for, and they are fine whatever the recorder makes of this.
        """
        try:
            self._async_import(data)
        except Exception:
            _LOGGER.exception(
                "Could not import ČHMÚ statistics for station %s", self._station_id
            )

    def _async_import(self, data: dict) -> None:
        """Build the statistics for this poll and queue them."""
        history = data.get("history")
        if not history:
            return

        if "recorder" not in self._hass.config.components:
            if not self._warned_about_recorder:
                self._warned_about_recorder = True
                _LOGGER.warning(
                    "No recorder is set up, so the 10 minute ČHMÚ measurements "
                    "for station %s cannot be kept as hourly statistics",
                    self._station_id,
                )
            return

        statistics = build_hourly_statistics(history, since=self._imported_from)
        if not statistics:
            return

        for key, rows in statistics.items():
            async_add_external_statistics(
                self._hass, self._metadata(key), [_as_row(row) for row in rows]
            )

        self._imported_from = newest_hour(statistics)
        _LOGGER.debug(
            "Imported %d hours of ČHMÚ statistics for station %s (%s)",
            hours_covered(statistics),
            self._station_id,
            ", ".join(sorted(statistics)),
        )

    def _metadata(self, key: str) -> StatisticMetaData:
        """Describe one element's statistic to the recorder."""
        spec = STATISTIC_ELEMENTS[key]
        metadata: dict[str, Any] = {
            "has_sum": False,
            # Shown in the statistics UI, where the station is not otherwise
            # visible - these rows belong to no entity.
            "name": f"{self._station_name} {key.replace('_', ' ')}",
            "source": DOMAIN,
            "statistic_id": statistic_id(self._station_id, key),
            "unit_of_measurement": spec.unit_of_measurement,
        }

        if StatisticMeanType is None:  # pragma: no cover - only on an older core
            metadata["has_mean"] = True
            return cast(StatisticMetaData, metadata)

        metadata["mean_type"] = _CIRCULAR_MEAN if spec.circular else _ARITHMETIC_MEAN
        metadata["unit_class"] = spec.unit_class
        return cast(StatisticMetaData, metadata)


def _as_row(statistic: HourlyStatistic) -> StatisticData:
    """Convert one built hour into the recorder's row shape."""
    row: dict[str, Any] = {"start": statistic.start, "mean": statistic.mean}
    if statistic.minimum is not None:
        row["min"] = statistic.minimum
    if statistic.maximum is not None:
        row["max"] = statistic.maximum
    if statistic.mean_weight is not None:
        row["mean_weight"] = statistic.mean_weight
    return cast(StatisticData, row)


class RainImporter:
    """Write one station's rain into the recorder as a running total.

    Unlike a mean, a total depends on everything before it, so rows cannot be
    written in any order: whatever is missing in front of the live feed has to
    go in first. The first import therefore fills in the past year from ČHMÚ's
    archive, and the same step closes the hole after Home Assistant was off
    for longer than the live feed reaches back.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        station_id: str,
        station_name: str,
    ) -> None:
        """Remember the station these statistics belong to."""
        self._hass = hass
        self._entry = entry
        self._station_id = station_id
        self._station_name = station_name
        self._archive = RainArchive(station_id_to_wsi(station_id), new_session())
        self._failed_backfills = 0
        self._backfilling = False
        # What the last poll offered: written already, or waiting for the
        # backfill that has to go in front of it.
        self._hours: dict[datetime, float] = {}

    async def async_import(self, data: dict) -> None:
        """Import the rain held by one poll's data. Must not raise."""
        try:
            await self._async_import(data)
        except Exception:
            _LOGGER.exception(
                "Could not import ČHMÚ rain statistics for station %s",
                self._station_id,
            )

    async def _async_import(self, data: dict) -> None:
        """Write this poll's hours, or start filling in what precedes them."""
        hours = complete_hours(data.get("rain", []))
        # Without a recorder StatisticsImporter has already said so.
        if not hours or "recorder" not in self._hass.config.components:
            return
        if self._backfilling:
            # Added to, not replaced: past midnight the live feed moves on by a
            # day, and the one it dropped is not written yet.
            self._hours = {**self._hours, **hours}
            return
        if hours == self._hours and not self._failed_backfills:
            return

        first = min(hours)
        stored = await self._async_stored_before(first)
        if stored is not None and stored[0] >= first - HOUR:
            self._write(hours, stored[1])
            self._hours = hours
            return

        self._hours = hours
        self._backfilling = True
        self._entry.async_create_background_task(
            self._hass,
            self._async_backfill(stored, first),
            name=f"chmu rain backfill {self._station_id}",
        )

    async def _async_stored_before(
        self, moment: datetime
    ) -> tuple[datetime, float] | None:
        """Return the newest stored hour before moment and its total."""
        rows = await get_instance(self._hass).async_add_executor_job(
            get_last_statistics,
            self._hass,
            STORED_ROWS_TO_CHECK,
            statistic_id(self._station_id, "precipitation"),
            False,
            {"sum"},
        )
        for row in rows.get(statistic_id(self._station_id, "precipitation"), []):
            stamp, total = row.get("start"), row.get("sum")
            if stamp is None or total is None:
                continue
            start = datetime.fromtimestamp(stamp, UTC)
            if start < moment:
                return start, total
        return None

    async def _async_backfill(
        self, stored: tuple[datetime, float] | None, first: datetime
    ) -> None:
        """Write the archived hours between the stored ones and the live feed.

        A failed download is tried again on the next poll. When it keeps
        failing the live hours go in without the past: they are the point.
        """
        if stored is None:
            start, base = _same_month_last_year(first), 0.0
        else:
            start, base = stored[0] + HOUR, stored[1]

        try:
            try:
                for month in months_between(start, first):
                    await self._hass.async_add_executor_job(
                        self._archive.load_month, month, start, first
                    )
            except Exception as err:
                self._failed_backfills += 1
                if self._failed_backfills < MAX_BACKFILL_ATTEMPTS:
                    _LOGGER.debug(
                        "Past rain for station %s is not available yet: %s",
                        self._station_id,
                        err,
                    )
                    return
                _LOGGER.warning(
                    "Could not download past rain for station %s, so its "
                    "statistics have a gap before %s: %s",
                    self._station_id,
                    first,
                    err,
                )

            past = self._archive.hours(start, first)
            self._write({**past, **self._hours}, base)
            self._failed_backfills = 0
            # The archive is only needed again after an outage.
            self._archive = RainArchive(
                station_id_to_wsi(self._station_id), new_session()
            )
            _LOGGER.debug(
                "Filled in %d hours of past rain for station %s",
                len(past),
                self._station_id,
            )
        except Exception:
            _LOGGER.exception(
                "Could not fill in past rain for station %s", self._station_id
            )
        finally:
            self._backfilling = False

    def _write(self, hours: dict[datetime, float], base: float) -> None:
        """Queue the hours, continuing the total from base."""
        metadata: dict[str, Any] = {
            "has_sum": True,
            "name": f"{self._station_name} precipitation",
            "source": DOMAIN,
            "statistic_id": statistic_id(self._station_id, "precipitation"),
            "unit_of_measurement": "mm",
        }
        if StatisticMeanType is None:  # pragma: no cover - only on an older core
            metadata["has_mean"] = False
        else:
            metadata["mean_type"] = StatisticMeanType.NONE
            metadata["unit_class"] = "distance"

        async_add_external_statistics(
            self._hass,
            cast(StatisticMetaData, metadata),
            [
                cast(StatisticData, {"start": hour, "state": amount, "sum": total})
                for hour, amount, total in running_total(hours, base)
            ],
        )


def _same_month_last_year(moment: datetime) -> datetime:
    """Return the start of moment's UTC month one year earlier."""
    return moment.astimezone(UTC).replace(
        year=moment.year - 1, day=1, hour=0, minute=0, second=0, microsecond=0
    )
