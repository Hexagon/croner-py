"""The Cron class: pattern evaluation and scheduling."""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import inspect
import threading
import warnings
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any, Callable, Optional, Union

from ._errors import CronError, CronWarning
from ._pattern import FIXED_TIME_RULES, LAST_OCCURRENCE, MODES, OCCURRENCE_BITMASKS, CronPattern
from ._zone import UTC, Zone, parse_iso

__all__ = ["Cron", "CronIterator", "CronValidation", "scheduled_jobs"]

DateLike = Union[datetime, date, str]

_ONE_SECOND = timedelta(seconds=1)
_ONE_MICROSECOND = timedelta(microseconds=1)
_ONE_DAY = timedelta(days=1)
_MAX_DELAY = 30.0  # never sleep longer than this, to survive suspend and clock steps
_SEARCH_YEARS = 400  # without a year field, the calendar repeats every 400 years

#: All named jobs. A job is added when created with a ``name``, and removed by ``stop()``.
scheduled_jobs: list[Cron] = []
_registry_lock = threading.Lock()


@dataclass(frozen=True)
class CronValidation:
    """The result of :meth:`Cron.validate`. True when the pattern and options are valid.

    When not, :attr:`message` is the message ``Cron()`` raises. When the error is about one
    field of the pattern, :attr:`field` names it and :attr:`value` is that field as written.
    """

    valid: bool
    message: Optional[str] = None
    field: Optional[str] = None
    value: Optional[str] = None

    def __bool__(self) -> bool:
        return self.valid


def _deprecated(old: str, new: str) -> None:
    """Warn about an API that is removed in croner-py 2.0, at the caller of the caller."""
    warnings.warn(
        f"{old} is deprecated and will be removed in croner 2.0, use {new} instead",
        DeprecationWarning,
        stacklevel=3,
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _weekday(year: int, month: int, day: int) -> int:
    """0 = Sunday ... 6 = Saturday"""
    return (date(year, month, day).weekday() + 1) % 7


class Cron:
    """A cron job, or a cron pattern to evaluate.

    :param pattern: A cron pattern (``"0 */5 * * * *"``), or a ``datetime`` /
        ISO 8601 string to run once.
    :param fn: Optional function to schedule. Called as ``fn(job, context)``;
        functions taking fewer arguments get fewer. Coroutine functions are run
        to completion in the worker thread.

    Keyword options mirror croner (JavaScript), in snake_case:

    :param name: Register the job in :data:`scheduled_jobs` under this name.
    :param paused: Start paused.
    :param kill: Start stopped. Deprecated, call ``stop()`` instead.
    :param catch: ``True`` to ignore errors from ``fn``, or a callable ``catch(error, job)``.
    :param daemon: Run the scheduler and the function in daemon threads, so they do
        not keep the process alive.
    :param unref: Deprecated alias of ``daemon``.
    :param max_runs: Maximum number of runs, a whole number >= 0. ``None`` for unlimited.
    :param interval: Minimum time between runs, in seconds or as a ``timedelta``.
    :param protect: Skip a run while the previous one is still running.
        ``True``, or a callable ``protect(job)`` called for each skipped run.
    :param start_at: Earliest run (inclusive). Naive datetimes and strings are read in the job's time zone.
    :param stop_at: Stop before this time (exclusive). Must be after ``start_at``.
    :param timezone: IANA time zone name (``"Europe/Stockholm"``) or a ``tzinfo``.
    :param utc_offset: Fixed UTC offset, in minutes or as a ``timedelta``. Cannot be
        combined with ``timezone``.
    :param dom_and_dow: Combine day-of-month and day-of-week with AND instead of OR.
    :param legacy_mode: Deprecated inverse of ``dom_and_dow``.
    :param day_offset: Shift every run by a number of days.
    :param mode: Field count mode: ``"auto"``, ``"5-part"``, ``"6-part"``, ``"7-part"``,
        ``"5-or-6-parts"`` or ``"6-or-7-parts"``.
    :param context: Passed as the second argument to ``fn``.
    :param alternative_weekdays: Quartz-style weekdays (1 = Sunday ... 7 = Saturday).
    :param sloppy_ranges: Accept non-standard steps like ``/10`` and ``5/10``.
    :param fixed_time_rule: Which jobs are fixed-time jobs in DST handling:
        ``"single-value"`` (default), ``"no-wildcard"`` or ``"all"``. See the README.
    :param allow_past: Let a one-off job dated in the past run immediately.
    :param loop: An ``asyncio`` event loop to run coroutine functions on, such as the
        application's own loop. Without it, each run gets a new loop of its own.

    Times without a time zone (naive datetimes and ISO strings without an offset)
    are read in the job's time zone, or in system local time if none is set.
    Returned datetimes are aware, in the job's time zone.
    """

    def __init__(
        self,
        pattern: Union[str, datetime, date],
        fn: Optional[Callable[..., Any]] = None,
        *,
        name: Optional[str] = None,
        paused: bool = False,
        kill: Optional[bool] = None,
        catch: Union[bool, Callable[[BaseException, Cron], Any]] = False,
        unref: Optional[bool] = None,
        daemon: Optional[bool] = None,
        max_runs: Optional[int] = None,
        interval: Union[int, timedelta] = 0,
        protect: Union[bool, Callable[[Cron], Any]] = False,
        start_at: Optional[DateLike] = None,
        stop_at: Optional[DateLike] = None,
        timezone: Union[str, tzinfo, None] = None,
        utc_offset: Union[int, timedelta, None] = None,
        dom_and_dow: Optional[bool] = None,
        legacy_mode: Optional[bool] = None,
        day_offset: int = 0,
        mode: str = "auto",
        context: Any = None,
        alternative_weekdays: bool = False,
        sloppy_ranges: bool = False,
        allow_past: bool = False,
        fixed_time_rule: str = "single-value",
        loop: Optional[asyncio.AbstractEventLoop] = None,
    ) -> None:
        if fn is not None and not callable(fn):
            raise CronError("fn must be callable")

        # ---- options
        if legacy_mode is not None:
            _deprecated("legacy_mode", "dom_and_dow")
            if dom_and_dow is None:
                dom_and_dow = not legacy_mode
        self.dom_and_dow: bool = bool(dom_and_dow)

        if mode not in MODES:
            raise CronError(
                "mode must be one of " + ", ".join(repr(m) for m in MODES)
            )
        if fixed_time_rule not in FIXED_TIME_RULES:
            raise CronError(
                "fixed_time_rule must be one of " + ", ".join(repr(r) for r in FIXED_TIME_RULES)
            )
        interval = _whole(interval, 1, "interval must be a whole number of seconds or a timedelta")
        if interval < 0:
            raise CronError("interval can not be negative")
        try:
            day_offset = int(day_offset)
        except (TypeError, ValueError):
            raise CronError(
                "day_offset must be a whole number of days"
            ) from None
        if timezone == "":
            timezone = None
        if utc_offset is not None:
            utc_offset = _whole(utc_offset, 60, "utc_offset must be a whole number of minutes or a timedelta")
            if not -870 <= utc_offset <= 870:
                raise CronError("utc_offset must be within -870 and 870 minutes (14.5 hours)")
            if timezone is not None:
                raise CronError("utc_offset and timezone can not be combined")
        if max_runs is not None and max_runs == float("inf") and not isinstance(max_runs, bool):
            _deprecated('max_runs=float("inf")', "max_runs=None")
            max_runs = None
        elif max_runs is not None:
            max_runs = _whole(max_runs, 1, "max_runs must be None or a whole number")
            if max_runs < 0:
                raise CronError("max_runs can not be negative")
        for flag, value in (("daemon", daemon), ("unref", unref)):
            if value is not None and not isinstance(value, bool):
                raise CronError(f"{flag} must be True or False")
        if daemon is not None and unref is not None and daemon != unref:
            raise CronError("daemon and unref are aliases, and can not have different values")
        if unref is not None:
            _deprecated("unref", "daemon")
        if kill is not None:
            _deprecated("kill", "stop()")
        daemon = bool(daemon if daemon is not None else unref)

        self.name: Optional[str] = name
        self.interval: int = interval
        self.day_offset: int = day_offset
        self.mode: str = mode
        self.context: Any = context
        self.catch = catch
        self.protect = protect
        self.daemon: bool = daemon
        self.allow_past: bool = allow_past
        self.alternative_weekdays: bool = alternative_weekdays
        self.sloppy_ranges: bool = sloppy_ranges
        self.fixed_time_rule: str = fixed_time_rule
        if loop is not None and not isinstance(loop, asyncio.AbstractEventLoop):
            raise CronError("loop must be an asyncio event loop")
        self.loop: Optional[asyncio.AbstractEventLoop] = loop
        self.timezone = timezone
        self.utc_offset = utc_offset
        self._zone = Zone(utc_offset if utc_offset is not None else timezone)

        # startAt and stopAt are read in the job's time zone, and runs are on whole seconds
        self._start_at_rounding = timedelta(0)
        self._stop_at_rounding = timedelta(0)
        self.start_at: Optional[datetime] = None
        self.stop_at: Optional[datetime] = None
        exact_start = self._to_instant(start_at) if start_at else None
        exact_stop = self._to_instant(stop_at) if stop_at else None
        if exact_start is not None and exact_stop is not None and exact_stop <= exact_start:
            raise CronError("stop_at must be after start_at")
        if exact_start is not None:
            self.start_at = self._to_whole_second(exact_start)
            self._start_at_rounding = self.start_at - exact_start
        if exact_stop is not None:
            self.stop_at = self._to_whole_second(exact_stop)
            self._stop_at_rounding = self.stop_at - exact_stop

        # ---- state
        self._lock = threading.RLock()
        self._kill = bool(kill)
        self._running = 0  # runs in progress; they overlap without protect, or with trigger()
        self._previous_run: Optional[datetime] = None
        self._current_run: Optional[datetime] = None
        self._max_runs: Optional[int] = max_runs
        self._paused = bool(paused)
        self._timer: Optional[threading.Timer] = None
        self._day_shift = timedelta(days=day_offset)
        # (start_at, run): the last run before now found by _calculate_previous_run
        self._last_interval_run: Optional[tuple[datetime, datetime]] = None
        self._once: Optional[datetime] = None
        self.fn: Optional[Callable[..., Any]] = None

        if isinstance(pattern, (datetime, date)) or (
            isinstance(pattern, str) and pattern.find(":") > 0
        ):
            self._once = self._to_instant(pattern)
            self.pattern = CronPattern("* * * * *")
        else:
            self.pattern = CronPattern(
                pattern,
                mode=mode,
                alternative_weekdays=alternative_weekdays,
                sloppy_ranges=sloppy_ranges,
                fixed_time_rule=fixed_time_rule,
            )
        p = self.pattern
        self._nearest_days = [i + 1 for i, v in enumerate(p.nearest_weekdays) if v]

        if self.name:
            with _registry_lock:
                if any(j.name == self.name for j in scheduled_jobs):
                    raise CronError(
                        f"a job named {self.name!r} already exists"
                    )
                scheduled_jobs.append(self)

        if fn is not None:
            self.fn = fn
            try:
                self._start(None)
            except BaseException:
                # The caller never receives the job, as when a warning is turned into an error,
                # so release its name and any timer (as croner JS #549)
                self.stop()
                raise

    # ================================================================ public API

    def next_run(self, start: Optional[DateLike] = None) -> Optional[datetime]:
        """The next run after ``start`` (default: now), or ``None``."""
        return self._output(self._next_target(start, _now(), start is not None))

    def next_runs(self, n: int, start: Optional[DateLike] = None) -> list[datetime]:
        """The next ``n`` runs after ``start`` (default: now, as ``next_run()``)."""
        if self._max_runs is not None and n > self._max_runs:
            n = self._max_runs
        # Without a date, start from now like next_run(), which counts the interval from the last run
        return [self._zone.aware(d) for d in self._enumerate(n, start, 1, start is not None)]

    def previous_runs(
        self, n: int, start: Optional[DateLike] = None, *, reference: Optional[DateLike] = None
    ) -> list[datetime]:
        """The ``n`` scheduled runs before ``start`` (default: now), most recent first.

        ``reference`` is the deprecated name of ``start``.
        """
        if reference is not None:
            if start is not None:
                raise TypeError("previous_runs() takes start or reference, not both")
            _deprecated("previous_runs(reference=...)", "previous_runs(start=...)")
            start = reference
        if self.start_at is not None and self.interval and self._once is None:
            end = self._to_instant(start) if start is not None else _now()
            try:
                runs = self._previous_interval_runs(n, end, self.start_at)
            except OverflowError:
                runs = []
            return [self._zone.aware(d) for d in runs]
        return [self._zone.aware(d) for d in self._enumerate(n, start, -1)]

    def enumerate(self, start: Optional[DateLike] = None) -> CronIterator:
        """A stateful iterator over runs strictly after ``start`` (default: now)."""
        return CronIterator(self, start)

    def __iter__(self) -> CronIterator:
        return CronIterator(self)

    def time_to_next(self, start: Optional[DateLike] = None) -> Optional[timedelta]:
        """Time from ``start`` (default: now) to the next run, or ``None``."""
        now = _now()
        nxt = self._next_target(start, now, start is not None)
        if nxt is None:
            return None
        reference = self._to_instant(start) if start is not None else now
        return nxt - reference

    def ms_to_next(self, start: Optional[DateLike] = None) -> Optional[int]:
        """Milliseconds from ``start`` (default: now) to the next run, or ``None``.

        Deprecated, use :meth:`time_to_next`, which returns a ``timedelta``.
        """
        _deprecated("ms_to_next()", "time_to_next()")
        remaining = self.time_to_next(start)
        return None if remaining is None else int(remaining / timedelta(milliseconds=1))

    def match(self, value: DateLike) -> bool:
        """Whether a date matches the pattern (or the one-off date), to the second."""
        instant = self._to_instant(value).replace(microsecond=0)
        if self._once is not None:
            return instant == self._once.replace(microsecond=0)
        return self._matches_wall(self._zone.wall(instant))

    def describe(self) -> str:
        """A human readable, English, description of the pattern."""
        from ._describe import describe

        return describe(self.pattern, self.dom_and_dow)

    def get_pattern(self) -> Optional[str]:
        """The original pattern, or ``None`` for a one-off job."""
        return None if self._once is not None else self.pattern.pattern

    def get_once(self) -> Optional[datetime]:
        """The date of a one-off job, or ``None``. Deprecated, use :attr:`once`."""
        _deprecated("get_once()", "the once property")
        return self.once

    @property
    def once(self) -> Optional[datetime]:
        """The date of a one-off job, or ``None``."""
        return self._output(self._once)

    @classmethod
    def validate(cls, pattern: Union[str, datetime, date], **options: Any) -> CronValidation:
        """Check a pattern and options without creating a job.

        They are read as ``Cron()`` reads them, so a string with a ``:`` is an ISO 8601 date.
        ``name`` is not checked, and :data:`scheduled_jobs` is left as it is. Raises
        ``TypeError`` for an option ``Cron()`` does not take, but no ``CronError``.

        >>> bool(Cron.validate("0 0 * * MON-FRI"))
        True
        >>> result = Cron.validate("0 0 32 * *")
        >>> bool(result), result.field, result.value
        (False, 'day', '32')
        >>> result.message
        'Invalid value for day: 32 (supported range: 1-31)'
        """
        options.pop("name", None)
        options.pop("fn", None)
        try:
            cls(pattern, **options)
        except CronError as e:
            return CronValidation(False, str(e), e.field, e.value)
        return CronValidation(True)

    @property
    def unref(self) -> bool:
        """Deprecated alias of :attr:`daemon`."""
        _deprecated("job.unref", "job.daemon")
        return self.daemon

    def is_running(self) -> bool:
        """Scheduled, and neither paused nor stopped, with a run ahead."""
        return (
            not self._paused
            and not self._kill
            and self.fn is not None
            and self._next_target(self._current_run, _now()) is not None
        )

    def is_stopped(self) -> bool:
        """Permanently stopped: through ``stop()``, or by a scheduled job that has no runs
        left (a one-off job that has run, ``max_runs`` used up or ``stop_at`` passed)."""
        return self._kill

    def is_busy(self) -> bool:
        """The scheduled function is currently running."""
        return self._running > 0

    def current_run(self) -> Optional[datetime]:
        """Start time of the current, or last, run."""
        return self._output(self._current_run)

    def previous_run(self) -> Optional[datetime]:
        """Start time of the previous run."""
        return self._output(self._previous_run)

    def runs_left(self) -> Optional[int]:
        """Number of runs left, ``None`` for unlimited."""
        return self._max_runs

    def stop(self) -> None:
        """Stop permanently, and remove the job from :data:`scheduled_jobs`."""
        with self._lock:
            self._kill = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        with _registry_lock:
            if self in scheduled_jobs:
                scheduled_jobs.remove(self)

    def pause(self) -> bool:
        """Pause. Returns False if the job is stopped."""
        self._paused = True
        return not self._kill

    def resume(self) -> bool:
        """Resume. Returns False if the job is stopped."""
        self._paused = False
        return not self._kill

    def schedule(self, fn: Optional[Callable[..., Any]] = None) -> Cron:
        """Schedule ``fn`` (or the function given to the constructor)."""
        return self._start(fn)

    def _start(self, fn: Optional[Callable[..., Any]]) -> Cron:
        """schedule(), also called directly by __init__ and __call__, so that a warning
        points at the code that called one of the three."""
        with self._lock:
            if fn is not None and self.fn is not None:
                raise CronError(
                    "a job can only schedule one function"
                )
            if fn is not None:
                if not callable(fn):
                    raise CronError("fn must be callable")
                self.fn = fn
            if self.fn is not None and not self._kill and self._next_target(None, _now()) is None:
                warnings.warn(
                    f"{self!r} has no runs ahead, so it never runs. Check the pattern, "
                    "start_at, stop_at and max_runs.",
                    CronWarning,
                    stacklevel=3,
                )
            self._schedule()
        return self

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Decorate a function, or call the scheduled function.

        A job without a function is a decorator: ``@Cron("* * * * *")`` schedules the
        decorated function and returns the job, so the job can be stopped and queried
        through the function's name. Calling a job that has a function calls the
        function directly, with the arguments given.
        """
        if self.fn is None:
            if len(args) != 1 or kwargs or not callable(args[0]):
                raise TypeError("a job without a function must be called with one function to decorate")
            fn = args[0]
            try:
                self._start(fn)
            except BaseException:
                # As in __init__: the decorated name never receives the job
                self.stop()
                raise
            for attr in ("__module__", "__name__", "__qualname__", "__doc__"):
                with contextlib.suppress(AttributeError, TypeError):
                    object.__setattr__(self, attr, getattr(fn, attr))
            self.__wrapped__ = fn
            return self
        return self.fn(*args, **kwargs)

    def trigger(self) -> None:
        """Run the function now, in the calling thread."""
        now = _now()
        self._begin_run(now)
        # The interval counts from this run too, so move a waiting run that would come too early
        with self._lock:
            if self.interval and self._timer is not None:
                self._schedule()
        self._run(now)

    def __repr__(self) -> str:
        what = self._once.isoformat() if self._once is not None else self.pattern.pattern
        return f"Cron({what!r})"

    # ============================================================ scheduling

    def _schedule(self, now: Optional[datetime] = None, pending: Optional[datetime] = None) -> None:
        with self._lock:
            if self._kill:
                return
            # A timer that is already set would run the job a second time
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            current = now or _now()

            # The run counted from the previous run. If the clock has stepped back past the current
            # run, search from now, so that target and wait agree.
            previous = self._current_run
            if previous is not None and previous > current:
                previous = None
            target = self._next_target(previous, current)

            # After a skipped run, keep its replacement across capped waits. Counting the interval
            # again from each wakeup would keep pushing the replacement into the future.
            if target is not None and target <= current and pending is not None and pending > current:
                target = pending

            # Without start_at, wait for the target while it is ahead: with interval, the next run
            # counted from now moves forward on each early wakeup, so a wait capped at _MAX_DELAY
            # would never reach a target further away. With start_at, the next run is on the
            # start_at grid, which a late run does not move. A target that has passed, as when
            # paused or blocked, waits for the next run from now.
            if target is not None and self.start_at is None and target > current:
                nxt: Optional[datetime] = target
            else:
                nxt = self._next_target(None, current)
            if target is None or nxt is None:
                # No runs left: a scheduled job is done, as if stopped
                if self.fn is not None:
                    self.stop()
                return

            wait = min((nxt - current).total_seconds(), _MAX_DELAY)
            if wait < 0:
                wait = 1.0 if self._paused else 0.0

            # A capped wakeup must respect both the next match and the minimum interval since the
            # last run, which can end later if a start_at job ran late.
            deadline = max(target, nxt)
            timer = threading.Timer(wait, self._check_trigger, args=(deadline,))
            timer.daemon = self.daemon
            self._timer = timer
            timer.start()

    def _check_trigger(self, target: datetime) -> None:
        with self._lock:
            # Ignore a timer that was replaced or cancelled after it had fired
            if self._kill or self._timer is not threading.current_thread():
                return
            self._timer = None
            now = _now()
            should_run = not self._paused and now >= target
            blocked = self._running > 0 and bool(self.protect)
            if should_run and not blocked:
                if self._max_runs is not None:
                    self._max_runs -= 1
                self._begin_run(now)
                worker = threading.Thread(target=self._run, args=(now,), daemon=self.daemon)
                worker.start()
            elif should_run and blocked and callable(self.protect):
                threading.Thread(target=self._call_protect, daemon=self.daemon).start()
            self._schedule(None if should_run else now, target)

    def _call_protect(self) -> None:
        self.protect(self)  # type: ignore[operator]

    def _begin_run(self, now: datetime) -> None:
        with self._lock:
            self._running += 1
            self._current_run = now

    def _run(self, now: datetime) -> None:
        try:
            if self.catch:
                try:
                    self._call_fn()
                except Exception as e:
                    if callable(self.catch):
                        with contextlib.suppress(Exception):
                            self.catch(e, self)
            else:
                self._call_fn()
        finally:
            with self._lock:
                self._previous_run = now
                self._running -= 1

    def _call_fn(self) -> None:
        fn = self.fn
        if fn is None:
            return
        result = fn(*_arguments(fn, self, self.context))
        if not inspect.isawaitable(result):
            return
        if self.loop is None:
            _run_awaitable(result)
            return

        async def runner() -> Any:
            return await result

        try:
            in_loop = asyncio.get_running_loop() is self.loop
        except RuntimeError:
            in_loop = False
        if not in_loop:
            # Wait for the run, so that protect, catch and is_busy() follow it
            asyncio.run_coroutine_threadsafe(runner(), self.loop).result()
            return
        # trigger() from a coroutine on the loop itself: waiting would block the loop
        task = self.loop.create_task(runner())
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        if task.cancelled() or not self.catch:
            return
        error = task.exception()
        if error is not None and callable(self.catch):
            with contextlib.suppress(Exception):
                self.catch(error, self)

    # ================================================================ search

    def _output(self, instant: Optional[datetime]) -> Optional[datetime]:
        return None if instant is None else self._zone.aware(instant)

    def _to_instant(self, value: DateLike) -> datetime:
        """An exact instant (aware, UTC). Naive values are read in the job's time zone."""
        if isinstance(value, str):
            value = parse_iso(value)
        elif isinstance(value, date) and not isinstance(value, datetime):
            value = datetime(value.year, value.month, value.day)
        elif not isinstance(value, datetime):
            raise CronError(f"expected a datetime, date or ISO 8601 string, got {type(value).__name__}")
        if value.tzinfo is not None and value.utcoffset() is not None:
            return value.astimezone(UTC)
        return self._zone.to_instant(value.replace(tzinfo=None))

    @staticmethod
    def _to_whole_second(instant: datetime) -> datetime:
        if instant.microsecond:
            return instant.replace(microsecond=0) + _ONE_SECOND
        return instant

    def _enumerate(
        self, n: int, reference: Optional[DateLike], direction: int, from_start: bool = False
    ) -> list[datetime]:
        runs: list[datetime] = []
        now = _now()
        current: Optional[DateLike] = reference
        while n > 0:
            n -= 1
            run = (
                self._next_target(current, now, from_start)
                if direction == 1
                else self._previous_target(current, now)
            )
            if run is None:
                break
            runs.append(run)
            current = run
            # Only the given start date is a start date, the runs after it are previous runs
            from_start = False
        return runs

    def _once_run(self) -> Optional[datetime]:
        """When a one-off job runs: its date, ``day_offset`` days later at the same wall
        clock time. A repeated time is its first occurrence, and a time in a DST gap moves
        forward by the length of the gap."""
        once = self._once
        if once is None or not self.day_offset:
            return once
        zone = self._zone
        return zone.to_instant(zone.wall(once) + self._day_shift)

    def _next_target(
        self, reference: Optional[DateLike], now: datetime, from_start: bool = False
    ) -> Optional[datetime]:
        """The next run after ``reference`` (default: ``now``). ``from_start`` says that
        ``reference`` is a start date given by the caller, not a previous run."""
        try:
            return self._next(
                None if reference is None else self._to_instant(reference),
                now,
                self.start_at,
                self.stop_at,
                from_start,
            )
        except OverflowError:
            return None

    def _previous_target(self, reference: Optional[DateLike], now: datetime) -> Optional[datetime]:
        try:
            return self._previous(
                self._to_instant(reference if reference is not None else now),
                self.start_at,
                self.stop_at,
            )
        except OverflowError:
            return None

    def _next(
        self,
        previous: Optional[datetime],
        now: datetime,
        start_at: Optional[datetime],
        stop_at: Optional[datetime],
        from_start: bool = False,
    ) -> Optional[datetime]:
        is_enumerating = previous is not None
        has_previous = previous is not None or self._current_run is not None

        # With start_at and interval and no previous run, find where the last run would have been.
        # With start_at in the future there is none, and the first run is the first match from
        # start_at on, not delayed by the interval.
        if previous is None and start_at is not None and self.interval:
            previous = self._calculate_previous_run(start_at, now)
            has_previous = previous is not None
        elif (
            from_start
            and previous is not None
            and start_at is not None
            and self.interval
            and self._once is None
        ):
            # A start date is not a run: with start_at, the runs sit on the grid counted from
            # start_at, so count the interval from the last of them at or before the start date,
            # as the scheduler does
            if previous >= start_at:
                last_run = self._calculate_previous_run(start_at, previous)
                if last_run is not None:
                    previous = last_run
                    has_previous = True
                else:
                    # The first run is still ahead, so the interval does not delay it
                    has_previous = False
        elif (
            previous is None
            and self.interval
            and self._current_run is not None
            and self._once is None
        ):
            # Without a start date, the interval counts from the last run, as the scheduler does.
            # If the run after it has passed, as when paused, the scheduler counts from now.
            last_run = self._current_run
            if last_run <= now:
                from_last_run = self._find_occurrence(last_run, 1, True)
                if from_last_run is not None and from_last_run > now:
                    previous = last_run

        reference = previous if previous is not None else now

        # Never search from before start_at. A run before start_at does not count, so the
        # interval does not delay the first run. Only pattern searches need the rounded
        # start_at: a one-off date can be earlier in that same second, so moving the
        # reference back would return it again.
        if start_at is not None and self._once is None and reference < start_at:
            reference = start_at - _ONE_SECOND
            has_previous = False

        once = self._once_run()
        if once is not None:
            found: Optional[datetime] = once
            past = reference - once
            if (
                self._before_start_at(once, start_at)
                or self._at_or_after_stop_at(once, stop_at)
                or (
                    self._current_run is not None
                    and once <= self._current_run
                )
                or (
                    past >= timedelta(0)
                    if is_enumerating
                    else (past > _ONE_SECOND and not self.allow_past)
                )
            ):
                return None
        else:
            found = self._find_occurrence(reference, 1, has_previous)

        if (
            found is None
            or (self._max_runs is not None and self._max_runs <= 0)
            or self._kill
            or (stop_at is not None and found >= stop_at)
        ):
            return None
        return found

    def _before_start_at(self, once: datetime, start_at: Optional[datetime]) -> bool:
        """Whether a one-off run is before ``start_at``. A one-off date is an exact instant, so it
        is compared with ``start_at`` as given, before rounding to whole seconds."""
        return start_at is not None and once < start_at - self._start_at_rounding

    def _at_or_after_stop_at(self, once: datetime, stop_at: Optional[datetime]) -> bool:
        """Whether a one-off run is at or after ``stop_at``, compared with ``stop_at`` as given,
        before rounding to whole seconds."""
        return stop_at is not None and once >= stop_at - self._stop_at_rounding

    def _previous(
        self,
        reference: Optional[datetime],
        start_at: Optional[datetime],
        stop_at: Optional[datetime],
    ) -> Optional[datetime]:
        ref = reference if reference is not None else _now()
        if stop_at is not None and ref > stop_at:
            ref = stop_at
        # A one-off date before start_at never runs, see _next
        once = self._once_run()
        if once is not None:
            if (
                once < ref
                and not self._before_start_at(once, start_at)
                and not self._at_or_after_stop_at(once, stop_at)
            ):
                return once
            return None
        found = self._find_occurrence(ref, -1)
        if found is None or (start_at is not None and found < start_at):
            return None
        return found

    def _calculate_previous_run(self, start_at: datetime, now: datetime) -> Optional[datetime]:
        """The last run at or before ``now``, counted from ``start_at``. ``None`` if the
        first run, the first match from ``start_at`` on, is still ahead.

        Each run is the first match at least ``interval`` after the one before, so the runs
        are walked one by one. On ordinary days (see :meth:`_ordinary_days`), the runs of a
        day only depend on the time of its first run, so the first run of the next day is
        remembered by that time, and whole days are skipped once a time comes round again.

        The runs since ``start_at`` are the same on every call, so the walk continues from
        the last run found by the call before. It starts over if that run is after ``now``,
        as when the clock went back or an iterator searches from an earlier time.
        """
        if start_at > now:
            return None
        cached = self._last_interval_run
        if cached is not None and cached[0] == start_at and cached[1] <= now:
            previous = cached[1]
        else:
            # start_at is not a run unless the pattern matches it, so start from the first match
            first_run = self._find_occurrence(start_at - _ONE_SECOND, 1)
            if first_run is None or first_run > now:
                return None
            previous = first_run
        step = timedelta(seconds=self.interval)
        skip_days = self.interval < 86400
        zone = self._zone
        next_first: dict[time, time] = {}  # time of the first run of a day -> of the next day
        first: Optional[datetime] = None  # wall clock time of the first run of the current day
        at_first = False  # ``previous`` is ``first``
        while previous + step <= now:
            if at_first and first is not None and skip_days:
                while True:
                    tod = next_first.get(first.time())
                    if tod is None or not self._ordinary_days(first.date()):
                        break
                    wall = datetime.combine(first.date() + _ONE_DAY, tod)
                    instant = zone.to_instant(wall)
                    if instant > now:
                        break
                    previous, first = instant, wall
                if previous + step > now:
                    break
            nxt = self._find_occurrence(previous, 1, True)
            # A run after now has not happened yet, it is the next run
            if nxt is None or nxt > now:
                break
            wall = zone.wall(nxt)
            if wall.date() != zone.wall(previous).date():
                if (
                    first is not None
                    and skip_days
                    and wall.date() == first.date() + _ONE_DAY
                    and self._ordinary_days(first.date())
                ):
                    next_first[first.time()] = wall.time()
                first = wall
                at_first = True
            else:
                at_first = False
            previous = nxt
        self._last_interval_run = (start_at, previous)
        return previous

    def _previous_interval_runs(
        self, n: int, end: datetime, start_at: datetime
    ) -> list[datetime]:
        """The last ``n`` runs before ``end`` with ``start_at`` and ``interval``, most recent
        first. Which times those are depends on the runs before them, so walk forward from
        ``start_at``, as the scheduler does, rather than back from ``end`` (as croner JS #550).

        The walk starts from the last run at or before ``end - n * interval``, found by
        :meth:`_calculate_previous_run`, which skips whole days. If there are fewer than ``n``
        runs from there to ``end``, it starts further back, down to the first run.
        """
        if n <= 0:
            return []
        if self.stop_at is not None and end > self.stop_at:
            end = self.stop_at
        first = self._find_occurrence(start_at - _ONE_SECOND, 1)
        if first is None or first >= end:
            return []
        span = timedelta(seconds=self.interval) * n
        while True:
            run: Optional[datetime] = None
            if end - first > span:
                run = self._calculate_previous_run(start_at, end - span)
            from_first = run is None or run == first
            runs: deque[datetime] = deque(maxlen=n)
            current: Optional[datetime] = first if run is None else run
            while current is not None and current < end:
                runs.append(current)
                current = self._find_occurrence(current, 1, True)
            if from_first or len(runs) == n:
                return list(reversed(runs))
            span *= 2

    def _ordinary_days(self, day: date) -> bool:
        """``day`` and the day after both match the date fields of the pattern, and the
        UTC offset stays the same through both."""
        p = self.pattern
        pattern_day = day - self._day_shift
        for d in (pattern_day, pattern_day + _ONE_DAY):
            if (
                (not p.star_year and not p.year[d.year])
                or not p.month[d.month - 1]
                or not self._day_match(d.year, d.month, d.day)
            ):
                return False
        zone = self._zone
        if zone.is_fixed:
            return True
        midnight = datetime.combine(day, time())
        offset = zone.utcoffset(zone.to_instant(midnight))
        return all(
            zone.utcoffset(zone.to_instant(midnight + timedelta(hours=h))) == offset
            for h in range(3, 49, 3)
        )

    # ---------------------------------------------------- DST aware search

    def _find_occurrence(
        self, reference: datetime, direction: int, has_previous: bool = False
    ) -> Optional[datetime]:
        """The first run after (direction 1) or before (-1) ``reference``.

        When the clock goes back, a range of wall clock times repeats, and one walk
        of the wall clock covers only one pass of it. If the reference is on the pass
        the search meets first, the other pass still lies ahead, so it is walked too,
        and the nearer match wins. Same algorithm as croner (JS) and croner-rust.

        The ``interval`` option is elapsed time from the previous run, which is the
        reference, so the search starts from the last second that is too soon. A DST
        change in between then neither shortens nor stretches it. Backward searches
        always count the interval.
        """
        zone = self._zone
        if self.interval > 1 and (direction == -1 or has_previous):
            try:
                reference = reference + timedelta(seconds=(self.interval - 1) * direction)
            except OverflowError:
                return None  # past year 1 or 9999
        found = self._walk(reference, reference, direction)

        if (self.pattern.is_fixed_time and direction == 1) or zone.is_fixed:
            return found
        if zone.fold_of(reference) != ("earlier" if direction == 1 else "later"):
            return found

        ref = reference.replace(microsecond=0)
        if direction == 1:
            edge = zone.find_offset_change(ref, ref + _ONE_DAY)
        else:
            edge = zone.find_offset_change(ref - _ONE_DAY, ref) - _ONE_SECOND

        if found is not None and (edge - found) * direction > timedelta(0):
            return found

        other = self._walk(edge, edge - _ONE_MICROSECOND * direction, direction, True)
        if found is None or other is None:
            return found if found is not None else other
        return other if (found - other) * direction > timedelta(0) else found

    def _walk(
        self,
        start: datetime,
        reference: datetime,
        direction: int,
        inclusive: bool = False,
    ) -> Optional[datetime]:
        """Walk the wall clock from ``start`` to the first match that runs after
        (direction 1) or before (-1) ``reference``."""
        # The search is on the pattern's wall clock, day_offset days before the actual one
        try:
            exact = self._zone.wall(start) - self._day_shift
        except (OverflowError, ValueError, OSError):
            return None
        wall = exact.replace(microsecond=0)

        # Searching back from a reference with a fraction of a second, its own second is
        # already past, so it is the first candidate. Not with an interval, also of one
        # second, as that second is too close to the reference.
        first_step = 0 if direction == -1 and exact.microsecond and not self.interval else 1

        limit_year = wall.year
        if inclusive and self._matches_wall(wall):
            candidate: Optional[datetime] = wall
        else:
            candidate = self._search(wall, first_step * direction, direction, limit_year)
        while candidate is not None:
            run = self._run_at(candidate, reference, direction)
            if run is not None:
                return run
            candidate = self._search(candidate, direction, direction, limit_year)
        return None

    def _run_at(self, match: datetime, reference: datetime, direction: int) -> Optional[datetime]:
        """When a matching wall clock time of the pattern runs, if that is ahead of ``reference``.

        It runs at the same wall clock time ``day_offset`` days later, so the DST rules
        below apply to the day it runs on.

        DST rules, shared with croner (JS) and croner-rust:

        * A time that occurs twice (fall back) runs once, at its first occurrence, for
          fixed-time jobs, and on both occurrences for interval jobs.
        * A time that doesn't exist (spring forward) is skipped by interval jobs, and runs
          when the clock has jumped forward for fixed-time jobs, if the date it has jumped
          to matches the date fields of the pattern. As in croner-rust, so a gap that
          ends at midnight moves a daily run to the next day.
        """
        zone = self._zone

        def ahead(instant: datetime) -> bool:
            return (instant - reference) * direction > timedelta(0)

        try:
            wall = match + self._day_shift
            resolved = zone.resolve(wall)
        except (OverflowError, ValueError, OSError):
            return None
        fixed_time = self.pattern.is_fixed_time

        if len(resolved) == 1:
            return resolved[0] if ahead(resolved[0]) else None
        if len(resolved) == 2:
            earlier, later = resolved
            if fixed_time:
                order = [earlier]
            elif direction == 1:
                order = [earlier, later]
            else:
                order = [later, earlier]
            for instant in order:
                if ahead(instant):
                    return instant
            return None
        if not fixed_time:
            return None
        # In a gap: the instants with the offsets after and before the change surround it
        after_offset = zone._at(wall, 1)
        before_offset = zone._at(wall, 0)
        gap_end = zone.find_offset_change(min(after_offset, before_offset), max(after_offset, before_offset))
        if ahead(gap_end) and self._date_matches(zone.wall(gap_end) - self._day_shift):
            return gap_end
        return None

    def _date_matches(self, w: datetime) -> bool:
        p = self.pattern
        return bool(
            (p.star_year or p.year[w.year])
            and p.month[w.month - 1]
            and self._day_match(w.year, w.month, w.day)
        )

    # -------------------------------------------------- wall clock search

    def _search(self, wall: datetime, step: int, direction: int, start_year: int) -> Optional[datetime]:
        """Step ``step`` seconds from ``wall``, then find the nearest matching wall
        clock time in ``direction``, inclusive."""
        try:
            return self._find_wall(wall + timedelta(seconds=step), direction, start_year)
        except (OverflowError, ValueError):
            return None

    def _find_wall(self, c: datetime, direction: int, start_year: int) -> Optional[datetime]:
        p = self.pattern
        forward = direction == 1
        while True:
            if p.star_year and abs(c.year - start_year) > _SEARCH_YEARS:
                return None

            # Year
            if not p.star_year and not p.year[c.year]:
                years = range(c.year + 1, 10000) if forward else range(c.year - 1, 0, -1)
                year = next((y for y in years if p.year[y]), None)
                if year is None:
                    return None
                c = datetime(year, 1, 1) if forward else datetime(year, 12, 31, 23, 59, 59)

            # Month
            if not p.month[c.month - 1]:
                if forward:
                    first = c.replace(day=1, hour=0, minute=0, second=0)
                    c = first + timedelta(days=_days_in_month(c.year, c.month))
                else:
                    c = c.replace(day=1, hour=23, minute=59, second=59) - _ONE_DAY
                continue

            # Day
            if not self._day_match(c.year, c.month, c.day):
                if forward:
                    c = c.replace(hour=0, minute=0, second=0) + _ONE_DAY
                else:
                    c = c.replace(hour=23, minute=59, second=59) - _ONE_DAY
                continue

            # Hour
            hour = _find(p.hour, c.hour, direction)
            if hour is None:
                if forward:
                    c = c.replace(hour=0, minute=0, second=0) + _ONE_DAY
                else:
                    c = c.replace(hour=23, minute=59, second=59) - _ONE_DAY
                continue
            if hour != c.hour:
                c = c.replace(hour=hour, minute=0, second=0) if forward else c.replace(hour=hour, minute=59, second=59)

            # Minute
            minute = _find(p.minute, c.minute, direction)
            if minute is None:
                if forward:
                    c = c.replace(minute=0, second=0) + timedelta(hours=1)
                else:
                    c = c.replace(minute=59, second=59) - timedelta(hours=1)
                continue
            if minute != c.minute:
                c = c.replace(minute=minute, second=0 if forward else 59)

            # Second
            second = _find(p.second, c.second, direction)
            if second is None:
                if forward:
                    c = c.replace(second=0) + timedelta(minutes=1)
                else:
                    c = c.replace(second=59) - timedelta(minutes=1)
                continue
            return c.replace(second=second)

    def _matches_wall(self, w: datetime) -> bool:
        p = self.pattern
        if not p.star_year and not p.year[w.year]:
            return False
        return bool(
            p.month[w.month - 1]
            and p.hour[w.hour]
            and p.minute[w.minute]
            and p.second[w.second]
            and self._day_match(w.year, w.month, w.day)
        )

    def _day_match(self, year: int, month: int, day: int) -> bool:
        p = self.pattern
        match = bool(p.day[day - 1])
        month_length = 0

        if not match and self._nearest_days:
            month_length = _days_in_month(year, month)
            for pattern_day in self._nearest_days:
                if _nearest_weekday(year, month, pattern_day, month_length) == day:
                    match = True
                    break

        if p.last_weekday or p.last_day_of_month:
            month_length = month_length or _days_in_month(year, month)
            if p.last_weekday and day == _last_weekday(year, month, month_length):
                match = True
            if p.last_day_of_month and day == month_length:
                match = True

        if not p.star_dow:
            bits = p.day_of_week[_weekday(year, month, day)]
            dow_match = False
            if bits:
                occurrence = (day - 1) // 7
                if occurrence < 5 and bits & OCCURRENCE_BITMASKS[occurrence]:
                    dow_match = True
                elif bits & LAST_OCCURRENCE:
                    month_length = month_length or _days_in_month(year, month)
                    dow_match = day + 7 > month_length
            if p.use_and_logic or self.dom_and_dow or p.star_dom:
                match = match and dow_match
            else:
                match = match or dow_match

        return match


def _whole(value: Union[int, float, timedelta], unit: int, message: str) -> int:
    """``value`` as a whole number of ``unit`` seconds, from a number or a ``timedelta``."""
    if isinstance(value, bool):
        raise CronError(message)
    if isinstance(value, timedelta):
        quotient, remainder = divmod(value, timedelta(seconds=unit))
        if remainder:
            raise CronError(message)
        return quotient
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise CronError(message) from None
    if not number.is_integer():
        raise CronError(message)
    return int(number)


def _find(table: Sequence[int], value: int, direction: int) -> Optional[int]:
    if direction == 1:
        for i in range(value, len(table)):
            if table[i]:
                return i
    else:
        for i in range(value, -1, -1):
            if table[i]:
                return i
    return None


def _last_weekday(year: int, month: int, month_length: int) -> int:
    weekday = _weekday(year, month, month_length)
    if weekday == 0:
        return month_length - 2
    if weekday == 6:
        return month_length - 1
    return month_length


def _nearest_weekday(year: int, month: int, day: int, month_length: int) -> int:
    """The weekday (Mon-Fri) nearest to ``day``, within the month, or -1."""
    if day > month_length:
        return -1
    weekday = _weekday(year, month, day)
    if weekday == 0:  # Sunday
        return day - 2 if day == month_length else day + 1
    if weekday == 6:  # Saturday
        return day + 2 if day == 1 else day - 1
    return day


def _arguments(fn: Callable[..., Any], job: Cron, context: Any) -> tuple[Any, ...]:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return (job, context)
    positional = 0
    for param in params:
        if param.kind == param.VAR_POSITIONAL:
            return (job, context)
        if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD):
            positional += 1
    return (job, context)[: min(positional, 2)]


def _run_awaitable(awaitable: Any) -> None:
    async def runner() -> Any:
        return await awaitable

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(runner())
        return
    # A loop is already running in this thread, run the coroutine in a thread of its own
    errors: list[BaseException] = []

    def target() -> None:
        try:
            asyncio.run(runner())
        except BaseException as e:
            errors.append(e)

    thread = threading.Thread(target=target)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]


class CronIterator(Iterator[datetime]):
    """Stateful iterator over the runs of a :class:`Cron`, strictly after a start date."""

    def __init__(self, cron: Cron, start: Optional[DateLike] = None) -> None:
        self._cron = cron
        runs = cron.runs_left()
        self._initial_max_runs: float = runs if runs is not None else float("inf")
        self._cursor: Optional[DateLike] = None
        self._cursor_is_start: bool = False
        self._now: datetime = _now()
        self._done: bool = False
        self._remaining: float = self._initial_max_runs
        self.reset(start)

    def __iter__(self) -> CronIterator:
        return self

    def __next__(self) -> datetime:
        if self._done or self._remaining <= 0:
            self._done = True
            raise StopIteration
        found = self._cron._next_target(self._cursor, self._now, self._cursor_is_start)
        if found is None:
            self._done = True
            raise StopIteration
        self._cursor = found
        self._cursor_is_start = False
        self._remaining -= 1
        return self._cron._zone.aware(found)

    def peek(self) -> Optional[datetime]:
        """The next run, without advancing, or ``None``."""
        if self._done or self._remaining <= 0:
            return None
        return self._cron._output(
            self._cron._next_target(self._cursor, self._now, self._cursor_is_start)
        )

    def reset(self, start: Optional[DateLike] = None) -> None:
        """Restart from ``start`` (default: now)."""
        self._cursor = start
        self._cursor_is_start = start is not None
        self._now = _now()
        self._done = False
        self._remaining = self._initial_max_runs
