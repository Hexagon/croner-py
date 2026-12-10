"""Pythonic additions: timedelta options, properties, daemon, decorator, pattern equality, CLI."""

import asyncio
import warnings
from datetime import datetime, timedelta, timezone

import pytest

from croner import Cron, CronError, CronPattern, CronValidation, CronWarning, scheduled_jobs
from croner.__main__ import main

UTC = timezone.utc


def test_time_to_next():
    job = Cron("0 0 12 * * *", timezone="UTC")
    assert job.time_to_next("2024-01-01T11:59:30Z") == timedelta(seconds=30)
    with pytest.deprecated_call(match="time_to_next"):
        assert job.ms_to_next("2024-01-01T11:59:30Z") == 30_000
    assert Cron("0 0 0 1 1 * 2000", timezone="UTC").time_to_next() is None


def test_once_property():
    job = Cron("2030-01-01T00:00:00Z", timezone="UTC")
    assert job.once == datetime(2030, 1, 1, tzinfo=UTC)
    with pytest.deprecated_call(match="once property"):
        assert job.get_once() == job.once
    assert Cron("* * * * *").once is None


def test_interval_and_utc_offset_accept_timedelta():
    a = Cron("* * * * * *", interval=timedelta(seconds=10), utc_offset=timedelta(hours=2))
    b = Cron("* * * * * *", interval=10, utc_offset=120)
    assert a.interval == b.interval == 10
    assert a.utc_offset == b.utc_offset == 120
    assert a.next_runs(3, "2024-01-01T00:00:00Z") == b.next_runs(3, "2024-01-01T00:00:00Z")
    assert Cron("* * * * *", utc_offset=timedelta(hours=-5, minutes=-30)).utc_offset == -330


@pytest.mark.parametrize(
    "options",
    [
        {"interval": timedelta(milliseconds=1500)},
        {"interval": 1.5},
        {"interval": True},
        {"interval": "ten"},
        {"utc_offset": timedelta(seconds=30)},
        {"utc_offset": timedelta(hours=15)},
    ],
)
def test_invalid_timedelta_options(options):
    with pytest.raises(CronError):
        Cron("* * * * *", **options)


def test_fixed_offset_tzinfo():
    job = Cron("0 0 12 * * *", timezone=timezone(timedelta(hours=2)))
    assert job.next_run("2024-06-01T00:00:00Z") == datetime(2024, 6, 1, 10, tzinfo=UTC)


def test_daemon_and_unref_are_aliases():
    with pytest.deprecated_call(match="job.daemon"):
        assert Cron("* * * * *", daemon=True).unref is True
    with pytest.deprecated_call(match="use daemon"):
        assert Cron("* * * * *", unref=True).daemon is True
    assert Cron("* * * * *").daemon is False
    with pytest.deprecated_call():
        assert Cron("* * * * *", daemon=True, unref=True).daemon is True
    with pytest.raises(CronError):
        Cron("* * * * *", daemon=True, unref=False)
    with pytest.raises(CronError):
        Cron("* * * * *", daemon=1)


def test_decorator_returns_callable_job():
    job = Cron("0 0 0 1 1 * 2099", paused=True, daemon=True)

    @job
    def add(a, b=0):
        """Add two numbers."""
        return a + b

    try:
        assert add is job
        assert add(1, b=2) == 3
        assert add.__name__ == "add"
        assert add.__doc__ == "Add two numbers."
        assert add.next_run() is not None
    finally:
        job.stop()


def test_calling_a_job_without_function_needs_a_function():
    with pytest.raises(TypeError):
        Cron("* * * * *")(42)
    with pytest.raises(TypeError):
        Cron("* * * * *")()


def test_pattern_equality():
    assert CronPattern("@daily") == CronPattern("0 0 * * *")
    assert CronPattern("0 0 * * SUN") == CronPattern("0 0 0 * * 7")
    assert CronPattern("0 0 * * *") != CronPattern("0 1 * * *")
    # */60 only matches minute 0, but is an interval job, with other DST handling
    assert CronPattern("*/60 0 * * *") != CronPattern("0 0 * * *")
    assert len({CronPattern("@hourly"), CronPattern("0 * * * *"), CronPattern("5 * * * *")}) == 2
    assert CronPattern("* * * * *") != "* * * * *"


def test_error_messages_use_python_names():
    with pytest.raises(CronError, match="utc_offset"):
        Cron("* * * * *", utc_offset=1000)
    with pytest.raises(CronError, match="day_offset"):
        Cron("* * * * *", day_offset="x")
    with pytest.raises(CronError, match="day_of_week"):
        CronPattern("* * * * 8")


def test_cli_lists_runs(capsys):
    assert main(["0 12 * * MON-FRI", "-t", "UTC", "-n", "2", "-s", "2024-01-05T00:00:00"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "At 12:00, on Monday, Tuesday, Wednesday, Thursday, and Friday.",
        "2024-01-05T12:00:00+00:00",
        "2024-01-08T12:00:00+00:00",
    ]


def test_cli_previous_runs(capsys):
    assert main(["@daily", "-t", "UTC", "-n", "2", "-p", "-s", "2024-01-05T12:00:00"]) == 0
    assert capsys.readouterr().out.splitlines()[1:] == ["2024-01-05T00:00:00+00:00", "2024-01-04T00:00:00+00:00"]


def test_cli_invalid_pattern(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["61 * * * *"])
    assert exit_info.value.code == 2
    assert "minute" in capsys.readouterr().err


# ------------------------------------------------------------------- validate


def test_validate_valid():
    for pattern, options in [
        ("0 0 * * MON-FRI", {}),
        ("@daily", {}),
        ("0 0 L * *", {}),
        ("0 0 31 2 *", {}),  # never matches, but valid
        ("2026-01-01T00:00:00", {"timezone": "Europe/Stockholm"}),
        ("0 0 * * 5-1", {"alternative_weekdays": True}),
        ("5/5 * * * *", {"sloppy_ranges": True}),
    ]:
        result = Cron.validate(pattern, **options)
        assert result
        assert result == CronValidation(True)


def test_validate_invalid():
    result = Cron.validate("0 0 32 * *")
    assert not result
    assert result == CronValidation(
        False, "Invalid value for day: 32 (supported range: 1-31)", "day", "32"
    )
    assert Cron.validate("0 0 * 1-13/2 *").field == "month"
    whole = Cron.validate("* * * *")
    assert not whole and whole.field is None and whole.value is None
    assert "unknown time zone" in Cron.validate("* * * * *", timezone="Mars/Olympus").message
    assert "ISO 8601" in Cron.validate("2026-13-01T00:00").message
    assert not Cron.validate("* * * * *", mode="5-part", interval=-1)
    assert not Cron.validate(12345)  # type: ignore[arg-type]


def test_validate_message_is_the_one_cron_raises():
    for pattern in ["0 0 32 * *", "* * * * 8", "0 0 5L * *", "* * * JANX *", "@reboot"]:
        with pytest.raises(CronError) as info:
            Cron(pattern)
        result = Cron.validate(pattern)
        assert (result.message, result.field, result.value) == (
            str(info.value),
            info.value.field,
            info.value.value,
        )


def test_validate_leaves_scheduled_jobs_alone():
    job = Cron("* * * * *", name="validate-taken")
    try:
        assert Cron.validate("* * * * *", name="validate-taken")
        assert Cron.validate("* * * * *", name="validate-new", fn=lambda: None)
        assert [j.name for j in scheduled_jobs if j.name and j.name.startswith("validate")] == ["validate-taken"]
    finally:
        job.stop()


def test_validate_raises_for_an_unknown_option():
    with pytest.raises(TypeError):
        Cron.validate("* * * * *", no_such_option=1)


# ------------------------------------------------------------------- warnings


def test_scheduling_a_job_that_never_runs_warns():
    with pytest.warns(CronWarning, match="never runs") as record:
        job = Cron("0 0 31 2 *", lambda: None)
    assert record[0].filename == __file__
    assert job.is_stopped()
    with pytest.warns(CronWarning) as record:

        @Cron("0 0 0 1 1 * 2020")
        def fn():
            pass

    assert record[0].filename == __file__
    with pytest.warns(CronWarning) as record:
        Cron("* * * * *", max_runs=0).schedule(lambda: None)
    assert record[0].filename == __file__


def test_no_warning_for_jobs_that_run_or_are_not_scheduled():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Cron("0 0 31 2 *").next_run()
        Cron("* * * * *", lambda: None).stop()


# ------------------------------------------------------------------- loop


def test_coroutines_run_on_the_given_loop():
    async def main():
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        job = Cron("* * * * * *", daemon=True, loop=loop)

        @job
        async def produce(job):
            assert asyncio.get_running_loop() is loop
            await queue.put(job)

        try:
            assert await asyncio.wait_for(queue.get(), 3) is job
        finally:
            job.stop()

    asyncio.run(main())


def test_loop_with_catch_and_protect():
    async def main():
        loop = asyncio.get_running_loop()
        errors = []
        busy = []
        job = Cron(
            "* * * * * *", daemon=True, loop=loop, protect=True, catch=lambda e, j: errors.append(e)
        )

        @job
        async def fail(job):
            busy.append(job.is_busy())
            await asyncio.sleep(0.1)
            raise ValueError("boom")

        try:
            await asyncio.sleep(1.5)
            assert errors and isinstance(errors[0], ValueError)
            assert busy[0] is True
            # trigger() from a coroutine on the loop does not block it
            count = len(errors)
            job.trigger()
            await asyncio.sleep(0.3)
            assert len(errors) > count
        finally:
            job.stop()

    asyncio.run(main())


def test_loop_must_be_an_event_loop():
    with pytest.raises(CronError, match="loop"):
        Cron("* * * * *", loop="loop")  # type: ignore[arg-type]


# ------------------------------------------------------------------- deprecations


def test_kill_is_deprecated():
    with pytest.deprecated_call(match=r"stop\(\)"):
        job = Cron("* * * * *", kill=True)
    assert job.is_stopped()


def test_previous_runs_reference_is_deprecated():
    job = Cron("0 0 12 * * *", timezone="UTC")
    expected = job.previous_runs(2, "2024-01-03T00:00:00Z")
    assert job.previous_runs(2, start="2024-01-03T00:00:00Z") == expected
    with pytest.deprecated_call(match="start="):
        assert job.previous_runs(2, reference="2024-01-03T00:00:00Z") == expected
    with pytest.raises(TypeError):
        job.previous_runs(2, "2024-01-03T00:00:00Z", reference="2024-01-03T00:00:00Z")


def test_deprecation_warnings_point_at_the_caller():
    with pytest.deprecated_call() as record:
        Cron("* * * * *").ms_to_next()
    assert record[0].filename == __file__
    with pytest.deprecated_call() as record:
        Cron("* * * * *", legacy_mode=False)
    assert record[0].filename == __file__
