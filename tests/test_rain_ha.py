"""Rain reaches the recorder as one unbroken running total.

The arithmetic is covered by tests/test_rain.py. Here a real recorder checks
what depends on it: that the total continues across polls, restarts and
outages, and that whatever is missing in front of the live feed goes in first.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip(
    "pytest_homeassistant_custom_component",
    reason="Home Assistant is not installed",
)

from homeassistant.components.recorder.statistics import (  # noqa: E402
    list_statistic_ids,
    statistics_during_period,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402
from pytest_homeassistant_custom_component.components.recorder.common import (  # noqa: E402
    async_wait_recording_done,
)

from custom_components.chmu import statistics_import  # noqa: E402
from custom_components.chmu.const import DOMAIN  # noqa: E402

RAIN = "chmu:11450_precipitation"
DAY = datetime(2026, 12, 24, tzinfo=UTC)
HOUR = timedelta(hours=1)

pytestmark = pytest.mark.usefixtures("quiet_warnings")


def _rows(start: datetime, amounts: list[float]) -> list[list]:
    """Build consecutive 10 minute rows, the first ending 10 minutes in."""
    return [
        [(start + timedelta(minutes=10 * (index + 1))).isoformat(), amount]
        for index, amount in enumerate(amounts)
    ]


def _poll(rows: list[list]) -> dict:
    """Build one poll's data around the rain rows."""
    return {
        "precipitation": rows[-1][1],
        "rain": rows,
        "station_name": "Plzeň, Mikulka",
        "timestamp": rows[-1][0],
        "history": {"precipitation": rows},
    }


class _Archive:
    """Archive double: serves what the test put in, counts what is asked."""

    past: dict[datetime, float] = {}
    failures = 0
    asked: list = []

    def __init__(self, wsi, session) -> None:
        """Match RainArchive."""

    def load_month(self, month, start, end) -> None:
        """Fail as often as told, then answer."""
        type(self).asked.append((month, start, end))
        if type(self).failures:
            type(self).failures -= 1
            raise RuntimeError("archive is down")

    def hours(self, start, end) -> dict[datetime, float]:
        """Return the past hours asked for."""
        return {h: mm for h, mm in type(self).past.items() if start <= h < end}


@pytest.fixture
def archive():
    """Replace the archive and keep every other download off the network."""
    _Archive.past, _Archive.failures, _Archive.asked = {}, 0, []
    response = MagicMock(status_code=500)
    response.raise_for_status.side_effect = RuntimeError("no network in this test")
    with (
        patch.object(statistics_import, "RainArchive", _Archive),
        patch("requests.Session.get", return_value=response),
    ):
        yield _Archive


async def _setup(hass, data: dict) -> MockConfigEntry:
    """Set up a rain station whose first poll returns the given data."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Plzeň, Mikulka",
        data={
            "station_id": "11450",
            "station_name": "Plzeň, Mikulka",
            "station_elements": ["precipitation"],
        },
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.chmu.api.ChmuApi.get_current_data", return_value=data
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    return entry


async def _refresh(hass, entry: MockConfigEntry, data: dict) -> None:
    """Run one more poll."""
    with patch(
        "custom_components.chmu.api.ChmuApi.get_current_data", return_value=data
    ):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def _stored(hass) -> list[tuple[datetime, float, float]]:
    """Read back every stored hour as (start, mm, total)."""
    stats = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        DAY - timedelta(days=800),
        None,
        {RAIN},
        "hour",
        None,
        {"state", "sum"},
    )
    return [
        (
            datetime.fromtimestamp(row["start"], UTC),
            round(row["state"], 1),
            round(row["sum"], 1),
        )
        for row in stats.get(RAIN, [])
    ]


async def test_the_first_import_puts_the_past_year_in_front(
    recorder_mock, enable_custom_integrations, archive, hass
):
    """The total starts with the archive and runs on into the live hours."""
    archive.past = {DAY - 48 * HOUR: 3.0, DAY - HOUR: 1.5}

    await _setup(hass, _poll(_rows(DAY, [0.1] * 6 + [0.2] * 6)))

    assert await _stored(hass) == [
        (DAY - 48 * HOUR, 3.0, 3.0),
        (DAY - HOUR, 1.5, 4.5),
        (DAY, 0.6, 5.1),
        (DAY + HOUR, 1.2, 6.3),
    ]
    assert archive.asked[0][1] == datetime(2025, 12, 1, tzinfo=UTC)
    assert [month.isoformat() for month, _, _ in archive.asked][::12] == [
        "2025-12-01",
        "2026-12-01",
    ]


async def test_the_statistic_is_described_as_a_sum_in_millimetres(
    recorder_mock, enable_custom_integrations, archive, hass
):
    """The statistics graph offers totals only for a statistic with a sum."""
    await _setup(hass, _poll(_rows(DAY, [0.1] * 6)))

    (meta,) = [
        meta
        for meta in await hass.async_add_executor_job(list_statistic_ids, hass)
        if meta["statistic_id"] == RAIN
    ]
    assert meta["has_sum"] is True
    assert meta["statistics_unit_of_measurement"] == "mm"
    assert meta["unit_class"] == "distance"


async def test_an_hour_still_filling_up_is_counted_once(
    recorder_mock, enable_custom_integrations, archive, hass
):
    """Every poll offers the same hours again, the newest with more rows."""
    entry = await _setup(hass, _poll(_rows(DAY, [0.1] * 8)))
    await _refresh(hass, entry, _poll(_rows(DAY, [0.1] * 14)))

    assert await _stored(hass) == [
        (DAY, 0.6, 0.6),
        (DAY + HOUR, 0.6, 1.2),
        (DAY + 2 * HOUR, 0.2, 1.4),
    ]


async def test_a_restart_continues_without_asking_the_archive(
    recorder_mock, enable_custom_integrations, archive, hass
):
    """What is stored already is where the total goes on from."""
    archive.past = {DAY - HOUR: 2.0}
    entry = await _setup(hass, _poll(_rows(DAY, [0.1] * 6)))
    asked = len(archive.asked)

    assert await hass.config_entries.async_unload(entry.entry_id)
    with patch(
        "custom_components.chmu.api.ChmuApi.get_current_data",
        return_value=_poll(_rows(DAY, [0.1] * 12)),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)

    assert (await _stored(hass))[-1] == (DAY + HOUR, 0.6, 3.2)
    assert len(archive.asked) == asked


async def test_an_outage_is_filled_from_the_archive(
    recorder_mock, enable_custom_integrations, archive, hass
):
    """Rain that fell while Home Assistant was off still counts."""
    entry = await _setup(hass, _poll(_rows(DAY, [0.1] * 6)))
    later = DAY + timedelta(days=5)
    archive.past = {DAY + timedelta(days=2): 7.0}
    archive.asked = []

    await _refresh(hass, entry, _poll(_rows(later, [0.5] * 6)))

    assert await _stored(hass) == [
        (DAY, 0.6, 0.6),
        (DAY + timedelta(days=2), 7.0, 7.6),
        (later, 3.0, 10.6),
    ]
    assert archive.asked[0][1:] == (DAY + HOUR, later)


async def test_an_unreachable_archive_is_tried_again_before_anything_is_written(
    recorder_mock, enable_custom_integrations, archive, hass
):
    """Writing the live hours first would leave no room for the past."""
    archive.past = {DAY - HOUR: 2.0}
    archive.failures = 1
    data = _poll(_rows(DAY, [0.1] * 6))

    entry = await _setup(hass, data)
    assert await _stored(hass) == []

    await _refresh(hass, entry, data)
    assert await _stored(hass) == [(DAY - HOUR, 2.0, 2.0), (DAY, 0.6, 2.6)]


async def test_live_rain_does_not_wait_for_a_dead_archive_forever(
    recorder_mock, enable_custom_integrations, archive, hass, caplog
):
    """After enough attempts the live hours are worth more than the past."""
    archive.failures = 1000
    data = _poll(_rows(DAY, [0.1] * 6))

    entry = await _setup(hass, data)
    for _ in range(statistics_import.MAX_BACKFILL_ATTEMPTS - 1):
        assert await _stored(hass) == []
        await _refresh(hass, entry, data)

    assert await _stored(hass) == [(DAY, 0.6, 0.6)]
    assert "Could not download past rain" in caplog.text


async def test_the_sensor_shows_the_rain_since_midnight(
    recorder_mock, enable_custom_integrations, archive, hass
):
    """The state is the day's total, the newest row an attribute."""
    await hass.config.async_set_time_zone("Europe/Prague")
    # 23:00 UTC is local midnight, so the first hour belongs to the day before.
    rows = _rows(DAY - 2 * HOUR, [1.0] * 6 + [0.1] * 5 + [0.3])

    await _setup(hass, _poll(rows))

    (state,) = [
        state
        for state in hass.states.async_all("sensor")
        if "precipitation" in state.entity_id
    ]
    assert state.state == "0.8"
    assert state.attributes["last_10_minutes"] == 0.3
    assert state.attributes["state_class"] == "total_increasing"
