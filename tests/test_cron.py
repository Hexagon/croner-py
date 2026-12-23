import asyncio
import threading
import time
import warnings
from datetime import datetime, timedelta, timezone, tzinfo

import pytest

from croner import Cron, CronError, CronWarning, scheduled_jobs

UTC = timezone.utc


def fmt(dates):
    return [d.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S") for d in dates]


# ------------------------------------------------------------------- options


def test_start_at_is_inclusive_stop_at_exclusive():
    job = Cron(
        "0 0 12 * * *",
        timezone="UTC",
        start_at="2024-01-02T12:00:00",
        stop_at="2024-01-04T12:00:00",
    )
    assert fmt(job.next_runs(5, "2024-01-01T00:00:00Z")) == [
        "2024-01-02 12:00:00",
        "2024-01-03 12:00:00",
    ]
    assert fmt(job.previous_runs(5, "2024-02-01T00:00:00Z")) == [
        "2024-01-03 12:00:00",
        "2024-01-02 12:00:00",
    ]


def test_start_at_is_read_in_job_timezone():
    job = Cron("0 0 * * * *", timezone="Asia/Tokyo", start_at="2024-01-01T09:00:00")
    assert fmt([job.next_run("2023-01-01T00:00:00Z")]) == ["2024-01-01 00:00:00"]


def test_start_at_with_sub_second_rounds_up():
    job = Cron("* * * * * *", timezone="UTC", start_at="2024-01-01T00:00:00.5Z")
    assert fmt([job.next_run("2023-01-01T00:00:00Z")]) == ["2024-01-01 00:00:01"]


def test_interval():
    job = Cron("* * * * * *", interval=10, timezone="UTC")
    assert fmt(job.next_runs(3, "2024-01-01T00:00:00Z")) == [
        "2024-01-01 00:00:10",
        "2024-01-01 00:00:20",
        "2024-01-01 00:00:30",
    ]


def test_interval_with_start_at_in_the_future():
    job = Cron("* * * * * *", interval=60, timezone="UTC", start_at="2099-01-01T00:00:00Z")
    assert fmt([job.next_run()]) == ["2099-01-01 00:00:00"]


def _walk_runs_from(job, start_at, now):
    """The runs from start_at one by one, as _calculate_previous_run did before it skipped days."""
    step = timedelta(seconds=job.interval)
    previous = job._find_occurrence(start_at - timedelta(seconds=1), 1)
    if previous is None or previous > now:
        return None
    while previous + step <= now:
        nxt = job._find_occurrence(previous, 1, True)
        if nxt is None or nxt > now:
            break
        previous = nxt
    return previous


@pytest.mark.parametrize(
    "pattern,interval,tz",
    [
        ("* * * * * *", 2, "UTC"),
        ("* * * * * *", 7, "Europe/Stockholm"),
        ("*/13 */3 * * * *", 61, "America/New_York"),
        ("0 * 9-17 * * 1-5", 3599, "Europe/London"),
        ("0 30 2 * * *", 3600, "America/New_York"),
        ("* * 0-2 * * *", 13, "Australia/Lord_Howe"),
        ("0 0,30 1,2,3 * * *", 300, "Europe/Stockholm"),
        ("*/20 * 23 L * *", 45, "Pacific/Chatham"),
        ("* * * * * *", 86399, "UTC"),
    ],
)
def test_interval_with_start_at_in_the_past_skips_days_exactly(pattern, interval, tz):
    job = Cron(pattern, interval=interval, timezone=tz)
    # Days to weeks across the spring forward and fall back of each zone
    days = 4 if interval < 10 else 40
    for now in (
        "2025-03-31T10:20:30Z",
        "2025-04-08T00:00:00Z",
        "2025-10-29T12:00:00Z",
        "2025-11-04T03:04:05Z",
    ):
        now = datetime.fromisoformat(now.replace("Z", "+00:00"))
        start_at = now - timedelta(days=days, seconds=4321)
        assert job._calculate_previous_run(start_at, now) == _walk_runs_from(job, start_at, now)


def test_interval_with_start_at_long_ago():
    # Runs from start_at every other second, a year of them, without walking every run
    now = datetime(2025, 6, 1, 12, 0, 1, tzinfo=UTC)
    job = Cron(
        "* * * * * *", interval=2, timezone="Europe/Stockholm", start_at=now - timedelta(days=365)
    )
    # The interval is elapsed time, so the DST changes in between do not shift the runs: a
    # year is a whole number of 2 second steps from start_at.
    assert job._calculate_previous_run(job.start_at, now) == datetime(2025, 6, 1, 12, 0, 1, tzinfo=UTC)


def test_max_runs_limits_next_runs():
    job = Cron("* * * * * *", max_runs=2)
    assert len(job.next_runs(10)) == 2
    assert job.runs_left() == 2
    assert len(list(job.enumerate())) == 2


def test_day_offset():
    job = Cron("0 0 0 L * *", timezone="UTC", day_offset=-1)
    assert fmt(job.next_runs(2, "2024-01-01T00:00:00Z")) == [
        "2024-01-30 00:00:00",
        "2024-02-28 00:00:00",
    ]
    assert fmt(job.previous_runs(1, "2024-02-01T00:00:00Z")) == ["2024-01-30 00:00:00"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"interval": -1},
        {"interval": "x"},
        {"utc_offset": 900},
        {"utc_offset": 60, "timezone": "UTC"},
        {"timezone": "Not/AZone"},
        {"mode": "foo"},
        {"day_offset": "x"},
        {"unref": "yes"},
    ],
)
def test_invalid_options(kwargs):
    with pytest.raises(CronError):
        Cron("* * * * *", **kwargs)


def test_tzinfo_object_as_timezone():
    from zoneinfo import ZoneInfo

    job = Cron("0 0 12 * * *", timezone=ZoneInfo("Europe/Stockholm"))
    assert fmt([job.next_run("2024-01-01T00:00:00Z")]) == ["2024-01-01 11:00:00"]


class _PytzLike(tzinfo):
    """Mimics a pytz zone: its own offset is local mean time, right offsets need localize()."""

    zone = "Europe/Stockholm"

    def localize(self, dt):  # pragma: no cover - never called
        raise AssertionError("not used")

    def utcoffset(self, dt):
        return timedelta(hours=1, minutes=12)

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "LMT"


def test_pytz_style_timezone_is_read_through_zoneinfo():
    job = Cron("0 0 12 * * *", timezone=_PytzLike())
    assert fmt([job.next_run("2025-06-01T00:00:00Z")]) == ["2025-06-01 10:00:00"]
    assert job.next_run("2025-06-01T00:00:00Z").utcoffset() == timedelta(hours=2)


def test_pytz_timezone():
    pytz = pytest.importorskip("pytz")
    job = Cron("0 0 12 * * *", timezone=pytz.timezone("Europe/Stockholm"))
    assert fmt(job.next_runs(2, "2025-03-29T00:00:00Z")) == [
        "2025-03-29 11:00:00",
        "2025-03-30 10:00:00",
    ]
    assert fmt([Cron("0 0 12 * * *", timezone=pytz.utc).next_run("2025-06-01T00:00:00Z")]) == [
        "2025-06-01 12:00:00"
    ]


def test_empty_timezone_means_local():
    assert Cron("* * * * *", timezone="").timezone is None


def test_inputs_types():
    job = Cron("0 0 12 * * *", timezone="UTC")
    expected = ["2024-01-01 12:00:00"]
    assert fmt([job.next_run("2024-01-01")]) == expected
    assert fmt([job.next_run("2024-01-01T00:00:00Z")]) == expected
    assert fmt([job.next_run("2024-01-01T01:00:00+01:00")]) == expected
    assert fmt([job.next_run(datetime(2024, 1, 1))]) == expected
    assert fmt([job.next_run(datetime(2024, 1, 1).date())]) == expected
    with pytest.raises(CronError):
        job.next_run("not a date")
    with pytest.raises(CronError):
        job.next_run(12345)  # type: ignore[arg-type]


def test_ms_to_next():
    job = Cron("0 0 12 * * *", timezone="UTC")
    with pytest.deprecated_call():
        assert job.ms_to_next("2024-01-01T11:59:59.5Z") == 500


# ---------------------------------------------------------------- one-off jobs


def test_once_job():
    future = datetime.now(UTC) + timedelta(days=1)
    job = Cron(future)
    assert job.get_pattern() is None
    assert job.once == future
    assert job.next_run() == future
    assert job.next_runs(3) == [future]
    assert job.match(future)
    assert job.previous_runs(1, future + timedelta(seconds=1)) == [future]


def test_once_job_from_string_in_timezone():
    job = Cron("2099-06-01T12:00:00", timezone="Asia/Tokyo")
    assert fmt([job.once]) == ["2099-06-01 03:00:00"]


def test_once_job_in_the_past():
    past = datetime.now(UTC) - timedelta(days=1)
    assert Cron(past).next_run() is None
    assert Cron(past, allow_past=True).next_run() == past


def test_once_job_in_the_same_second_as_start_at_is_returned_only_once():
    start_at = "2026-06-10T12:00:00.300Z"
    for once in (start_at, "2026-06-10T12:00:00.700Z"):
        job = Cron(once, paused=True, start_at=start_at)
        at = datetime.fromisoformat(once.replace("Z", "+00:00"))
        before = at - timedelta(milliseconds=1)
        after = at + timedelta(milliseconds=1)

        assert job.time_to_next(before) == timedelta(milliseconds=1)
        assert job.next_run(at) is None
        assert job.time_to_next(after) is None
        assert job.next_runs(3, before) == [at]
        assert job.previous_runs(3, after) == [at]

        it = job.enumerate(before)
        assert next(it) == at
        assert it.peek() is None
        assert next(it, None) is None


def test_once_job_in_the_same_second_as_stop_at_runs_only_before_stop_at():
    reference = datetime(2026, 6, 10, tzinfo=UTC)
    after = datetime(2026, 6, 11, tzinfo=UTC)
    stop_iso = "2026-06-10T12:00:00.300Z"
    for options in ({"timezone": "UTC"}, {"utc_offset": 60}):
        for stop_at in (stop_iso, datetime.fromisoformat(stop_iso.replace("Z", "+00:00"))):
            before = Cron("2026-06-10T12:00:00.299Z", paused=True, stop_at=stop_at, **options)
            assert before.next_run(reference) == datetime(2026, 6, 10, 12, 0, 0, 299000, tzinfo=UTC)
            assert len(before.previous_runs(1, after)) == 1
            for once in ("2026-06-10T12:00:00.300Z", "2026-06-10T12:00:00.700Z"):
                stopped = Cron(once, paused=True, stop_at=stop_at, **options)
                assert stopped.next_run(reference) is None
                assert stopped.previous_runs(1, after) == []
                assert stopped.next_runs(3, reference) == []


# ------------------------------------------------------------------- iterator


def test_enumerate_and_peek():
    job = Cron("0 0 * * * *", timezone="UTC")
    it = job.enumerate("2024-01-01T00:00:00Z")
    assert fmt([it.peek()]) == ["2024-01-01 01:00:00"]
    first, second = next(it), next(it)
    assert fmt([first, second]) == ["2024-01-01 01:00:00", "2024-01-01 02:00:00"]
    it.reset("2024-06-01T00:00:00Z")
    assert fmt([next(it)]) == ["2024-06-01 01:00:00"]


def test_enumerate_ends():
    job = Cron("0 0 0 1 1 * 2030-2031", timezone="UTC")
    assert fmt(job.enumerate("2024-01-01T00:00:00Z")) == [
        "2030-01-01 00:00:00",
        "2031-01-01 00:00:00",
    ]


def test_previous_runs_count_from_start_at_with_interval():
    # The runs are at 01:00, 03:00, 05:00 and 07:00, not two hours back from the reference
    # (croner JS #550)
    job = Cron("0 * * * *", timezone="UTC", interval=7200, start_at="2026-01-01T01:00:00Z")
    assert fmt(job.next_runs(4, "2026-01-01T00:30:00Z")) == [
        "2026-01-01 01:00:00", "2026-01-01 03:00:00", "2026-01-01 05:00:00", "2026-01-01 07:00:00"
    ]
    expected = ["2026-01-01 07:00:00", "2026-01-01 05:00:00", "2026-01-01 03:00:00"]
    assert fmt(job.previous_runs(3, "2026-01-01T08:30:00Z")) == expected
    assert fmt(job.previous_runs(3, "2026-01-01T07:30:00Z")) == expected
    # A run earlier in the same second is included, a run at the reference is not
    assert fmt(job.previous_runs(1, "2026-01-01T07:00:00.500Z")) == ["2026-01-01 07:00:00"]
    assert fmt(job.previous_runs(1, "2026-01-01T07:00:00Z")) == ["2026-01-01 05:00:00"]
    # Not before start_at, and fewer runs when there are fewer
    assert fmt(job.previous_runs(5, "2026-01-01T04:00:00Z")) == ["2026-01-01 03:00:00", "2026-01-01 01:00:00"]
    assert job.previous_runs(3, "2026-01-01T01:00:00Z") == []
    assert job.previous_runs(0, "2026-01-01T08:30:00Z") == []
    stopped = Cron("0 * * * *", timezone="UTC", interval=7200, start_at="2026-01-01T01:00:00Z",
                   stop_at="2026-01-01T05:00:00Z")
    assert fmt(stopped.previous_runs(3, "2026-01-01T08:30:00Z")) == ["2026-01-01 03:00:00", "2026-01-01 01:00:00"]


@pytest.mark.parametrize(
    "pattern, interval, tz",
    [
        ("*/5 * * * *", 420, "Europe/Stockholm"),
        ("0 0 */2 * * *", 10801, "America/New_York"),
        ("30 9-17 * * 1-5", 5400, "Australia/Lord_Howe"),
        ("0 0 1,15 * *", 90000, "UTC"),
    ],
)
def test_previous_runs_with_interval_are_the_runs_from_start_at(pattern, interval, tz):
    # Over DST changes: the same runs as enumerating forward from start_at
    options = {"interval": interval, "timezone": tz, "start_at": "2026-02-20T00:00:00Z"}
    reference = "2026-04-20T00:00:00Z"
    runs = Cron(pattern, **options).next_runs(100000, "2026-02-19T23:59:59Z")
    runs = [r for r in runs if r < datetime(2026, 4, 20, tzinfo=UTC)]
    job = Cron(pattern, **options)
    assert job.next_run(reference) is not None  # leaves a later run in the cache
    assert job.previous_runs(25, reference) == runs[::-1][:25]
    assert Cron(pattern, **options).previous_runs(len(runs) + 5, reference) == runs[::-1]


# -------------------------------------------------------------- named jobs


def test_named_jobs():
    job = Cron("* * * * *", name="named-job-test")
    assert job in scheduled_jobs
    with pytest.raises(CronError):
        Cron("* * * * *", name="named-job-test")
    job.stop()
    assert job not in scheduled_jobs
    assert job.is_stopped()
    Cron("* * * * *", name="named-job-test").stop()


def test_named_job_is_released_when_scheduling_fails():
    # The caller never gets the job, so its name must be free for a new try (croner JS #549)
    options = {"name": "release-on-error", "start_at": "1999-01-01T00:00:00Z", "stop_at": "2000-01-01T00:00:00Z"}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(CronWarning):
            Cron("* * * * *", lambda: None, **options)
        assert all(j.name != "release-on-error" for j in scheduled_jobs)
        with pytest.raises(CronWarning):
            Cron("* * * * *", **options)(lambda: None)
        assert all(j.name != "release-on-error" for j in scheduled_jobs)
    Cron("* * * * *", lambda: None, name="release-on-error", paused=True).stop()


# ----------------------------------------------------------------- scheduling


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_schedule_runs_and_max_runs():
    calls = []
    job = Cron("* * * * * *", lambda j, ctx: calls.append(ctx), max_runs=2, context="ctx", daemon=True)
    try:
        assert wait_for(lambda: len(calls) == 2, 4)
        time.sleep(1.2)
        assert calls == ["ctx", "ctx"]
        assert job.runs_left() == 0
        assert job.previous_run() is not None
        assert not job.is_running()
    finally:
        job.stop()


def test_callback_arity():
    calls = []
    jobs = [
        Cron("* * * * * *", lambda: calls.append(0), max_runs=1, daemon=True),
        Cron("* * * * * *", lambda j: calls.append(1), max_runs=1, daemon=True),
    ]
    try:
        assert wait_for(lambda: sorted(calls) == [0, 1], 3)
    finally:
        for j in jobs:
            j.stop()


def test_decorator_and_trigger():
    calls = []
    job = Cron("0 0 0 1 1 * 2099", paused=True, daemon=True)

    @job
    def task(j):
        calls.append(j)

    try:
        assert task is job
        assert job.fn is task.__wrapped__
        assert task.__name__ == "task"
        job.trigger()
        assert calls == [job]
        assert job.current_run() is not None
        with pytest.raises(CronError):
            job.schedule(lambda: None)
    finally:
        job.stop()


def test_async_function():
    done = threading.Event()

    async def task():
        await asyncio.sleep(0)
        done.set()

    job = Cron("* * * * * *", task, max_runs=1, daemon=True)
    try:
        assert done.wait(3)
    finally:
        job.stop()


def test_catch():
    errors = []

    def boom():
        raise RuntimeError("boom")

    job = Cron("* * * * * *", boom, max_runs=1, catch=lambda e, j: errors.append(str(e)), daemon=True)
    try:
        assert wait_for(lambda: errors == ["boom"], 3)
        assert not job.is_busy()
    finally:
        job.stop()


def test_protect():
    blocked = []
    release = threading.Event()
    job = Cron(
        "* * * * * *",
        lambda: release.wait(5),
        protect=lambda j: blocked.append(j),
        daemon=True,
    )
    try:
        assert wait_for(lambda: len(blocked) >= 1, 4)
        assert job.is_busy()
    finally:
        release.set()
        job.stop()


def test_pause_resume_stop():
    calls = []
    job = Cron("* * * * * *", lambda: calls.append(1), paused=True, daemon=True)
    try:
        time.sleep(1.5)
        assert calls == []
        assert not job.is_running()
        assert job.resume()
        assert job.is_running()
        assert wait_for(lambda: len(calls) >= 1, 3)
        job.stop()
        count = len(calls)
        time.sleep(1.5)
        assert len(calls) == count
        assert not job.pause()
        assert not job.resume()
    finally:
        job.stop()


@pytest.mark.parametrize("max_runs", [-1, 1.5, True, False, "x"])
def test_invalid_max_runs(max_runs):
    with pytest.raises(CronError, match="max_runs"):
        Cron("* * * * *", max_runs=max_runs)


@pytest.mark.parametrize("max_runs,expected", [(None, None), (0, 0), (3, 3), (2.0, 2)])
def test_valid_max_runs(max_runs, expected):
    assert Cron("* * * * *", max_runs=max_runs).runs_left() == expected


def test_max_runs_infinity_is_deprecated():
    with pytest.deprecated_call(match="max_runs=None"):
        assert Cron("* * * * *", max_runs=float("inf")).runs_left() is None


def test_max_runs_zero_never_runs():
    assert Cron("* * * * *", max_runs=0).next_run() is None


@pytest.mark.parametrize(
    "start_at,stop_at",
    [
        ("2025-02-01", "2025-01-01"),
        ("2025-01-01", "2025-01-01"),
        ("2025-01-01T00:00:00.5Z", "2025-01-01T00:00:00.5Z"),
    ],
)
def test_stop_at_must_be_after_start_at(start_at, stop_at):
    with pytest.raises(CronError, match="stop_at must be after start_at"):
        Cron("0 12 * * *", start_at=start_at, stop_at=stop_at)


def test_stop_at_after_start_at_is_compared_as_instants():
    # 01:00 in Stockholm is 00:00 UTC, so stop_at is after start_at
    start = "2025-01-01T00:30:00+00:00"
    job = Cron("* * * * *", timezone="Europe/Stockholm", start_at=start, stop_at="2025-01-01T01:45")
    assert job.next_run("2025-01-01T00:00:00Z") == datetime(2025, 1, 1, 0, 30, tzinfo=UTC)
    with pytest.raises(CronError):
        Cron("* * * * *", timezone="Europe/Stockholm", start_at=start, stop_at="2025-01-01T01:15")


# ------------------------------------------------------------ interval with start_at


def _frozen_now(monkeypatch, value):
    from croner import _cron

    monkeypatch.setattr(_cron, "_now", lambda: value)


def test_interval_with_past_start_at_does_not_skip_the_next_run(monkeypatch):
    # The match after previous + interval is still ahead, it is the next run
    _frozen_now(monkeypatch, datetime(2026, 12, 3, 23, 58, tzinfo=UTC))
    job = Cron("0 0 0 * * *", timezone="UTC", interval=3600, start_at="2026-12-03T21:58:56.770Z")
    assert fmt([job.next_run()]) == ["2026-12-04 00:00:00"]
    assert fmt(job.next_runs(2)) == ["2026-12-04 00:00:00", "2026-12-05 00:00:00"]


def test_interval_with_future_start_at_runs_at_the_first_match(monkeypatch):
    _frozen_now(monkeypatch, datetime(2026, 12, 9, tzinfo=UTC))
    start_at = "2026-12-12T10:30:00Z"
    for pattern, interval, first in [
        ("0 0 12 * * *", 3600, "2026-12-12 12:00:00"),
        ("0 0 * * * *", 60, "2026-12-12 11:00:00"),
        ("0 0 * * * *", 7200, "2026-12-12 11:00:00"),
        ("* * * * * *", 3600, "2026-12-12 10:30:00"),
    ]:
        job = Cron(pattern, timezone="UTC", interval=interval, start_at=start_at)
        assert fmt([job.next_run()]) == [first], pattern
        assert fmt([next(job.enumerate())]) == [first], pattern
    job = Cron("0 0 12 * * *", timezone="UTC", interval=3600, start_at=start_at)
    assert fmt(job.next_runs(2)) == ["2026-12-12 12:00:00", "2026-12-13 12:00:00"]


def test_interval_with_past_start_at_continues_from_the_last_run_found(monkeypatch):
    from croner import _cron

    start = datetime(2026, 3, 1, tzinfo=UTC)
    now = [start + timedelta(days=30)]
    monkeypatch.setattr(_cron, "_now", lambda: now[0])
    options = {"interval": 7, "timezone": "America/New_York", "start_at": start}
    job = Cron("*/3 * * * * *", **options)
    # Across the DST change on 8 March, back 36 hours and forward 48 hours
    for step in (timedelta(seconds=5), timedelta(hours=-36), timedelta(hours=48), timedelta(seconds=11)):
        now[0] += step
        assert job.next_run() == Cron("*/3 * * * * *", **options).next_run()
    calls = []
    original = job._find_occurrence
    monkeypatch.setattr(job, "_find_occurrence", lambda *a, **k: calls.append(1) or original(*a, **k))
    job.next_run()
    assert len(calls) <= 2


def test_next_runs_from_a_date_after_start_at_stay_on_the_start_at_grid():
    # The job runs at 01:00, 03:00, 05:00 and so on Europe/Stockholm time, so searching from
    # 02:00 gives 03:00, not 02:00 plus the interval
    job = Cron("0 * * * *", interval=7200, start_at="2026-06-01T01:00:00", timezone="Europe/Stockholm")
    utc = lambda runs: [r.astimezone(UTC).strftime("%Y-%m-%dT%H:%M") for r in runs]  # noqa: E731
    assert utc(job.next_runs(3, "2026-06-01T00:00:00Z")) == ["2026-06-01T01:00", "2026-06-01T03:00", "2026-06-01T05:00"]
    assert utc([job.next_run("2026-06-01T00:00:00Z")]) == ["2026-06-01T01:00"]
    assert job.time_to_next("2026-06-01T00:00:00Z") == timedelta(hours=1)
    assert utc([next(job.enumerate("2026-06-01T00:00:00Z"))]) == ["2026-06-01T01:00"]
    # Searching from before start_at gives the same grid
    assert utc(job.next_runs(3, "2026-05-31T20:00:00Z")) == ["2026-05-31T23:00", "2026-06-01T01:00", "2026-06-01T03:00"]


def test_next_run_counts_the_interval_from_the_last_run(monkeypatch):
    from croner import _cron

    start = datetime(2026, 3, 7, 12, tzinfo=UTC)
    now = [start]
    monkeypatch.setattr(_cron, "_now", lambda: now[0])
    job = Cron("* * * * * *", timezone="UTC", interval=5)
    job.trigger()
    # The run is at 12:00:05, five seconds after the last one, wherever in between we ask
    for elapsed in (0, 2, 4):
        now[0] = start + timedelta(seconds=elapsed)
        assert job.next_run() == start + timedelta(seconds=5), elapsed
        assert job.time_to_next() == timedelta(seconds=5 - elapsed), elapsed
        assert job.next_runs(1) == [job.next_run()], elapsed
    # Once that time has passed, as when the job is paused, the interval counts from now, as the
    # scheduler does
    now[0] = start + timedelta(seconds=12)
    assert job.next_run() == start + timedelta(seconds=17)


def test_next_runs_without_a_date_starts_from_now(monkeypatch):
    from croner import _cron

    start = datetime(2026, 3, 7, 12, tzinfo=UTC)
    now = [start]
    monkeypatch.setattr(_cron, "_now", lambda: now[0])
    for interval in (0, 120):
        now[0] = start
        job = Cron("0 * * * * *", timezone="UTC", interval=interval)
        job.trigger()
        # The last run was half an hour ago, as when the job has been paused
        now[0] = start + timedelta(minutes=30, seconds=20)
        runs = job.next_runs(3)
        assert runs[0] == job.next_run(), interval
        iterator = job.enumerate()
        assert runs == [next(iterator) for _ in range(3)], interval
        assert runs[0] > now[0], interval


# ------------------------------------------------------------ scheduling state


def test_jobs_that_finish_on_their_own_are_stopped():
    once = Cron(datetime.now(UTC) + timedelta(milliseconds=100), lambda: None, name="done-once")
    max_runs = Cron("* * * * * *", lambda: None, name="done-max", max_runs=1)
    until = Cron("* * * * * *", lambda: None, name="done-until", stop_at=datetime.now(UTC) + timedelta(seconds=1.1))
    time.sleep(2.5)
    for job in (once, max_runs, until):
        assert job.is_stopped(), job.name
        assert not job.is_running()
        assert job not in scheduled_jobs
    # The names can be used again
    Cron("* * * * *", name="done-once").stop()


def test_a_job_without_function_is_not_stopped():
    job = Cron("0 0 0 1 1 * 2000")
    assert job.next_run() is None
    assert not job.is_stopped()


def test_is_busy_and_protect_with_overlapping_runs():
    release = threading.Event()
    calls = []

    def fn():
        calls.append(1)
        if len(calls) == 1:
            release.wait(5)

    job = Cron("* * * * * *", fn, protect=True)
    try:
        long_run = threading.Thread(target=job.trigger)
        long_run.start()
        time.sleep(0.05)
        job.trigger()  # a short run, which ends first
        assert job.is_busy()
        time.sleep(1.5)
        # No scheduled run while the long run goes on
        assert len(calls) == 2
    finally:
        release.set()
        job.stop()
    long_run.join()
    assert not job.is_busy()


def test_schedule_again_does_not_run_twice():
    counter = []
    job = Cron("* * * * * *", lambda: counter.append(1))
    job.schedule()
    job.schedule()
    time.sleep(2.05)
    job.stop()
    assert 1 <= len(counter) <= 3
    count = len(counter)
    time.sleep(1.2)
    assert len(counter) == count


def test_schedule_inside_the_function_does_not_run_twice():
    counter = []

    def fn(job):
        counter.append(1)
        job.schedule()

    job = Cron("* * * * * *", fn, max_runs=3)
    time.sleep(4.2)
    job.stop()
    assert len(counter) == 3


# ------------------------------------------------------------ timer loop with a fake clock


class _FakeTimers:
    """Replaces ``threading`` in croner._cron: timers are queued and fired by ``run``, threads run
    at once, and the clock only moves when a timer fires."""

    def __init__(self, monkeypatch, start):
        from croner import _cron

        self.now = start
        self.queue = []
        self.current = None
        clock = self

        class Timer:
            def __init__(self, delay, fn, args=()):
                self.delay, self.fn, self.args, self.cancelled, self.daemon = delay, fn, args, False, True

            def start(self):
                self.due = clock.now + timedelta(seconds=self.delay)
                clock.queue.append(self)

            def cancel(self):
                self.cancelled = True

        class Thread:
            def __init__(self, target=None, args=(), daemon=None):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        fake = type("threading", (), {})()
        fake.Timer, fake.Thread, fake.RLock, fake.Lock = Timer, Thread, threading.RLock, threading.Lock
        fake.current_thread = lambda: clock.current
        monkeypatch.setattr(_cron, "threading", fake)
        monkeypatch.setattr(_cron, "_now", lambda: clock.now)

    def run(self, until, before=None, after=None, late=0.0):
        """Fire timers until ``until`` seconds have passed. ``before`` and ``after`` are called with
        the elapsed seconds around each timer, ``late`` delays the first timer."""
        start = self.now
        while self.queue:
            timer = self.queue.pop(0)
            if timer.cancelled:
                continue
            self.now += timedelta(seconds=timer.delay + late)
            late = 0.0
            elapsed = (self.now - start).total_seconds()
            if elapsed > until:
                break
            if before:
                before(elapsed)
            self.current = timer
            timer.fn(*timer.args)
            if after:
                after(elapsed)


def _elapsed_runs(timers, start):
    runs = []
    return runs, lambda: runs.append((timers.now - start).total_seconds())


@pytest.mark.parametrize(
    ("pattern", "interval", "skipped", "expected"),
    [("0 * * * * *", 0, 120, [60, 180]), ("0,45 * * * * *", 45, 105, [45, 165])],
)
def test_resuming_after_a_skipped_run_waits_for_the_next_match(monkeypatch, pattern, interval, skipped, expected):
    # Waits are capped at 30 seconds. The capped wakeup after a run skipped while paused must not
    # run the job for the skipped run (croner #513).
    start = datetime(2025, 1, 1, tzinfo=UTC)
    timers = _FakeTimers(monkeypatch, start)
    runs, fn = _elapsed_runs(timers, start)
    job = Cron(pattern, fn, timezone="UTC", interval=interval)
    timers.run(
        expected[1],
        before=lambda t: t == skipped and job.pause(),
        after=lambda t: t == skipped and job.resume(),
    )
    job.stop()
    assert runs == expected


def test_a_run_blocked_by_protect_is_not_made_up_off_pattern(monkeypatch):
    start = datetime(2025, 1, 1, tzinfo=UTC)
    timers = _FakeTimers(monkeypatch, start)
    runs, fn = _elapsed_runs(timers, start)
    job = Cron("0 * * * * *", fn, timezone="UTC", protect=True)
    # A run that is still going at 120 seconds blocks the run then
    timers.run(
        180,
        before=lambda t: t == 120 and setattr(job, "_running", job._running + 1),
        after=lambda t: t == 120 and setattr(job, "_running", job._running - 1),
    )
    job.stop()
    assert runs == [60, 180]


@pytest.mark.parametrize("interval", [20, 30, 31, 45, 75])
def test_interval_runs_interval_seconds_apart(monkeypatch, interval):
    # The wait after a run is counted from that run, not again from each capped wakeup (croner #510)
    start = datetime(2025, 1, 1, tzinfo=UTC)
    timers = _FakeTimers(monkeypatch, start)
    runs, fn = _elapsed_runs(timers, start)
    job = Cron("* * * * * *", fn, timezone="UTC", interval=interval)
    timers.run(1 + 3 * interval)
    job.stop()
    assert runs == [1 + i * interval for i in range(4)]


def test_a_late_run_skips_the_next_start_at_match_across_capped_waits(monkeypatch):
    # The first run is a second late, at 2, leaving 44 seconds until the start_at match at 46. The
    # next one is at 91, so the timer waking up at 76 must not run the job.
    start = datetime(2025, 1, 1, tzinfo=UTC)
    timers = _FakeTimers(monkeypatch, start)
    runs, fn = _elapsed_runs(timers, start)
    job = Cron("* * * * * *", fn, timezone="UTC", interval=45, start_at=start + timedelta(seconds=1))
    timers.run(140, late=1.0)
    job.stop()
    assert runs == [2, 91, 136]


def test_previous_runs_leave_out_a_one_off_date_before_start_at():
    job = Cron("2025-01-01T12:00:00Z", timezone="UTC", start_at="2025-01-02T00:00:00Z")
    assert job.next_run("2024-12-01T00:00:00Z") is None
    assert job.previous_runs(3, "2025-01-05T00:00:00Z") == []
    later = Cron("2025-01-03T12:00:00Z", timezone="UTC", start_at="2025-01-02T00:00:00Z")
    assert fmt(later.previous_runs(3, "2025-01-05T00:00:00Z")) == ["2025-01-03 12:00:00"]


@pytest.mark.parametrize(("start_at_second", "expected"), [(None, [1, 8, 18, 28]), (1, [1, 8, 21, 31])])
def test_the_interval_counts_from_a_manual_trigger(monkeypatch, start_at_second, expected):
    # A run by trigger() moves a waiting run that would come less than interval after it, also when
    # that run is less than the 30 second cap away (croner #551)
    start = datetime(2025, 1, 1, tzinfo=UTC)
    timers = _FakeTimers(monkeypatch, start)
    runs, fn = _elapsed_runs(timers, start)
    start_at = start + timedelta(seconds=start_at_second) if start_at_second else None
    job = Cron("* * * * * *", fn, timezone="UTC", interval=10, start_at=start_at)

    def fire_next():
        timer = timers.queue.pop()
        timers.now = timer.due
        timers.current = timer
        timer.fn(*timer.args)

    fire_next()
    timers.now = start + timedelta(seconds=8)
    job.trigger()
    following = job.next_run()
    while len(runs) < 4 and timers.now < start + timedelta(seconds=60):
        fire_next()
    job.stop()
    assert runs == expected
    if start_at is None:
        assert following == start + timedelta(seconds=expected[2])
