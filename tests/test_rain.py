"""Rain totals: what the published rows add up to."""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.chmu.rain import (
    complete_hours,
    hourly_rain,
    hourly_rain_from_totals,
    months_between,
    rain_today,
    running_total,
)
from custom_components.chmu.rain_archive import RainArchive

PRAGUE = ZoneInfo("Europe/Prague")
CHRISTMAS = json.loads(
    (Path(__file__).parent / "fixtures" / "rain_11450_christmas.json").read_text()
)
BOTH_DAYS = CHRISTMAS["SRA10M"]["20261224"] + CHRISTMAS["SRA10M"]["20261225"]


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def test_the_rows_add_up_to_the_hourly_totals_chmu_publishes():
    """Every hour of two wet days matches ČHMÚ's own SRA1H to the tenth."""
    built = complete_hours(BOTH_DAYS)
    published = hourly_rain_from_totals(CHRISTMAS["SRA1H"])

    shared = built.keys() & published.keys()
    assert len(shared) == 47
    assert {hour: built[hour] for hour in shared} == {
        hour: published[hour] for hour in shared
    }
    assert sum(published.values()) > 10


def test_a_row_counts_for_the_hour_it_ends_in():
    """02:00 closes the hour from 01:00, it does not open the next one."""
    rows = [["2026-12-24T01:10:00Z", 0.1], ["2026-12-24T02:00:00Z", 0.2]]

    assert hourly_rain(rows) == {_utc(2026, 12, 24, 1): 0.3}


def test_the_hour_the_oldest_row_cuts_in_half_is_left_out():
    """A day file opens with the last row of the hour before it."""
    rows = [["2026-12-25T00:00:00Z", 0.3], ["2026-12-25T00:10:00Z", 0.2]]

    assert complete_hours(rows) == {_utc(2026, 12, 25, 0): 0.2}
    assert complete_hours(rows[1:]) == {_utc(2026, 12, 25, 0): 0.2}


def test_unusable_rows_do_not_cost_the_hour():
    """ČHMÚ leaves a failed measurement empty."""
    rows = [
        ["2026-12-24T01:10:00Z", ""],
        ["2026-12-24T01:20:00Z", None],
        ["2026-12-24T01:30:00Z", 0.4],
        ["nonsense", 9.9],
        ["2026-12-24T01:40:00Z"],
    ]

    assert hourly_rain(rows) == {_utc(2026, 12, 24, 1): 0.4}
    assert complete_hours([]) == {}


def test_today_starts_at_local_midnight():
    """23:00 UTC is midnight in Prague in winter; its row ends the old day."""
    rows = [
        ["2026-12-24T22:50:00Z", 1.0],
        ["2026-12-24T23:00:00Z", 1.0],
        ["2026-12-24T23:10:00Z", 0.3],
        ["2026-12-25T00:00:00Z", 0.4],
    ]

    assert rain_today(rows, PRAGUE) == 0.7
    assert rain_today(rows[:2], PRAGUE) == 2.0
    assert rain_today([], PRAGUE) is None


def test_today_only_grows_while_the_day_lasts():
    """The state class promises it."""
    totals = [
        rain_today(BOTH_DAYS[:end], PRAGUE) or 0.0
        for end in range(1, len(BOTH_DAYS) + 1)
    ]
    drops = [i for i in range(1, len(totals)) if totals[i] < totals[i - 1]]

    # 2026-12-24T23:10Z and 2026-12-25T23:10Z open a new local day.
    assert [BOTH_DAYS[i][0] for i in drops] == [
        "2026-12-24T23:10:00Z",
        "2026-12-25T23:10:00Z",
    ]


def test_running_total_continues_from_the_base():
    """Hours come out in order whatever order they went in."""
    hours = {_utc(2026, 1, 1, 2): 0.2, _utc(2026, 1, 1, 1): 0.1}

    assert running_total(hours, 5.0) == [
        (_utc(2026, 1, 1, 1), 0.1, 5.1),
        (_utc(2026, 1, 1, 2), 0.2, 5.3),
    ]


def test_months_between_covers_both_ends():
    """The end is exclusive, so midnight on the first is not a month more."""
    assert months_between(_utc(2025, 11, 1), _utc(2026, 1, 15, 3)) == [
        date(2025, 11, 1),
        date(2025, 12, 1),
        date(2026, 1, 1),
    ]
    assert months_between(_utc(2025, 12, 5), _utc(2026, 1, 1)) == [date(2025, 12, 1)]


# --- archive -----------------------------------------------------------------

WSI = "0-20000-0-11450"


def _file(element: str, rows: list[list]) -> dict:
    return {"data": {"data": {"values": [[WSI, element, *row, "", 0] for row in rows]}}}


def _session(files: dict[str, dict]) -> MagicMock:
    """Serve the given files by the end of their URL, 404 for the rest."""

    def get(url: str, timeout: int) -> MagicMock:
        response = MagicMock()
        found = next((body for name, body in files.items() if url.endswith(name)), None)
        response.status_code = 404 if found is None else 200
        response.json.return_value = found
        return response

    session = MagicMock()
    session.get.side_effect = get
    return session


def _urls(session: MagicMock) -> list[str]:
    return [call.args[0].split("/data/", 1)[1] for call in session.get.call_args_list]


@pytest.fixture
def _today(monkeypatch):
    """Fix the archive's clock at 2026-12-26."""

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 26, 10, tzinfo=tz)

    monkeypatch.setattr("custom_components.chmu.rain_archive.datetime", _Clock)


def _whole_november() -> list[list]:
    """Hourly totals for every hour of the month, 0.1 mm each."""
    start = _utc(2026, 11, 1)
    return [
        [(start + timedelta(hours=hour)).isoformat(), 0.1] for hour in range(30 * 24)
    ]


def test_archive_reads_a_finished_month_from_one_hourly_file(_today):
    """One request for the whole month when all its hours are there."""
    session = _session(
        {"1hour/11/1h-0-20000-0-11450-202611.json": _file("SRA1H", _whole_november())}
    )
    archive = RainArchive(WSI, session)
    span = (_utc(2026, 11, 1), _utc(2026, 12, 1))
    archive.load_month(date(2026, 11, 1), *span)
    archive.load_month(date(2026, 11, 1), *span)

    # The first total closes October, the last hour is in December's file.
    hours = archive.hours(*span)
    assert min(hours) == _utc(2026, 11, 1, 0)
    assert max(hours) == _utc(2026, 11, 30, 22)
    assert len(_urls(session)) == 1


@pytest.mark.parametrize("hourly", [None, _whole_november()[:400]])
def test_archive_reads_ten_minute_rows_when_the_hourly_file_falls_short(_today, hourly):
    """Rain-only stations have no hourly file, and a short one loses rain."""
    files = {
        "10min/11/10m-0-20000-0-11450-202611.json": _file(
            "SRA10M", [["2026-11-20T00:10:00Z", 0.1], ["2026-11-20T01:00:00Z", 0.2]]
        )
    }
    if hourly:
        files["1h-0-20000-0-11450-202611.json"] = _file("SRA1H", hourly)
    archive = RainArchive(WSI, _session(files))
    span = (_utc(2026, 11, 1), _utc(2026, 12, 1))
    archive.load_month(date(2026, 11, 1), *span)

    assert archive.hours(*span) == {_utc(2026, 11, 20, 0): 0.3}


def test_archive_reads_the_running_month_by_days_and_only_those_needed(_today):
    """Daily files, with the live feed standing in for the newest."""
    session = _session(
        {
            "recent/data/10min/10m-0-20000-0-11450-20261223.json": _file(
                "SRA10M", [["2026-12-23T04:40:00Z", 0.4]]
            ),
            "now/data/10m-0-20000-0-11450-20261224.json": _file(
                "SRA10M", [["2026-12-24T00:00:00Z", 0.7], ["2026-12-24T02:20:00Z", 0.1]]
            ),
        }
    )
    archive = RainArchive(WSI, session)
    span = (_utc(2026, 12, 23, 2), _utc(2026, 12, 24, 3))
    archive.load_month(date(2026, 12, 1), *span)

    assert archive.hours(*span) == {
        _utc(2026, 12, 23, 4): 0.4,
        _utc(2026, 12, 23, 23): 0.7,
        _utc(2026, 12, 24, 2): 0.1,
    }
    # The daily hourly files stop at 11:00, so they are not even asked for.
    assert _urls(session) == [
        "10min/10m-0-20000-0-11450-20261223.json",
        "10min/10m-0-20000-0-11450-20261224.json",
        "10m-0-20000-0-11450-20261224.json",
    ]


def test_archive_reads_last_month_by_days_until_it_is_rolled_up(_today):
    """The monthly file appears some time into the next month."""
    session = _session(
        {
            "10m-0-20000-0-11450-20261130.json": _file(
                "SRA10M", [["2026-11-30T10:10:00Z", 0.5]]
            )
        }
    )
    archive = RainArchive(WSI, session)
    span = (_utc(2026, 11, 29), _utc(2026, 12, 1))
    archive.load_month(date(2026, 11, 1), *span)

    assert archive.hours(*span) == {_utc(2026, 11, 30, 10): 0.5}


def test_archive_reports_an_unreachable_server_and_can_be_asked_again(_today):
    """A failure must not pass for a month without rain."""
    session = MagicMock()
    session.get.return_value.status_code = 503
    session.get.return_value.raise_for_status.side_effect = RuntimeError("503")
    archive = RainArchive(WSI, session)
    span = (_utc(2026, 11, 1), _utc(2026, 12, 1))

    for _ in range(2):
        with pytest.raises(RuntimeError):
            archive.load_month(date(2026, 11, 1), *span)
    assert session.get.call_count == 2
    assert archive.hours(*span) == {}
