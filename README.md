# Croner - Cron for Python

Croner is available for [JavaScript/TypeScript](https://github.com/Hexagon/croner) · [Rust](https://github.com/Hexagon/croner-rust) · **Python** · [.NET](https://github.com/Hexagon/croner-dotnet) · [C++](https://github.com/Hexagon/croner-cpp)

Parse and evaluate cron patterns, enumerate runs across time zones and DST, and schedule functions.
No dependencies beyond the standard library. Python 3.9+.

*   **Evaluate patterns** without scheduling anything: next and previous runs, matching, iteration.
*   **Schedule functions** in threads, or as a decorator. Plain and `async def` functions both work.
*   **Time zone aware.** Returns aware `datetime` objects in any `zoneinfo` time zone, a fixed UTC offset,
    or system local time, with well defined behavior when the clock changes for DST.
*   **Extended syntax** from the [Open Cron Pattern Standard](https://github.com/open-source-cron/ocps)
    (OCPS) 1.0 - 1.4: optional seconds and years, `L`, `W`, `#`, `+` and `?`.
*   Over-run protection, error handling, pausing, max runs, intervals, start and stop dates, day offsets.
*   Human readable descriptions of patterns.
*   Fully typed (`py.typed`).

Quick examples:

```python
from itertools import islice

from croner import Cron

# Run a function at the fifth second of every minute
job = Cron("5 * * * * *", lambda: print("This will run every fifth second"))

# As a decorator, with over-run protection. The decorated name is the job.
@Cron("*/5 * * * * *", protect=True)
def every_five_seconds(job):
    print("Every five seconds, never overlapping. Next run:", job.next_run())

every_five_seconds.pause()

# Run once, at a specific date and time
job = Cron("2027-01-23T00:00:00", lambda: print("Yay!"), timezone="Asia/Kolkata")

# The next 100 Sundays
next_sundays = Cron("0 0 * * SUN").next_runs(100)

# A job is an iterator over its upcoming runs
for run in islice(Cron("0 9 * * MON-FRI", timezone="Europe/Stockholm"), 5):
    print(run.isoformat())

# Every Monday in January 2025: enumerate() from a start date stops at stop_at (exclusive)
mondays = list(Cron("0 0 * * MON", stop_at="2025-02-01").enumerate("2025-01-01"))

# Days left to Christmas Eve (a timedelta)
days_left = Cron("0 0 24 12 *").time_to_next().days

# Describe a pattern
print(Cron("0 12 * * MON-FRI").describe())  # At 12:00, on Monday, Tuesday, Wednesday, Thursday, and Friday.
```

## Installation

```bash
pip install croner
```

On Windows, which has no system time zone database, also install `tzdata` to use the `timezone` option:
`pip install croner[tzdata]`.

## Documentation

### Signature

`Cron` takes a pattern, an optional function, and keyword options:

```python
# - pattern: Cron pattern, datetime (run once), or ISO 8601 string (run once)
# - fn: Optional function to schedule
# - options: Keyword options (optional)
job = Cron("* * * * * *", max_runs=1)

# If the function is omitted, it can be scheduled later
job.schedule(lambda job, context: None)
```

The function is called as `fn(job, context)`, where `context` is the `context` option. A function that
takes fewer arguments gets fewer: `fn(job)` or `fn()`. Coroutine functions (`async def`) are run to
completion with `asyncio.run()` in the worker thread, so each run gets a new event loop.

To run them on your application's event loop instead, so they can use what is bound to it (a client
session, a database pool, an `asyncio.Queue`), pass the loop as `loop`:

```python
async def main():
    @Cron("*/5 * * * * *", daemon=True, loop=asyncio.get_running_loop())
    async def poll():
        await session.get(...)  # the application's aiohttp session
    ...
```

The worker thread waits for each run, so `protect`, `catch` and `is_busy()` follow it. The loop has
to be running: while it is blocked or stopped, runs wait, and with `protect` later runs are skipped.
After the loop is closed, a run raises `RuntimeError`, which `catch` receives. `trigger()` called from
a coroutine on the loop itself starts the run as a task and returns without waiting for it.

Each run happens in a thread of its own, so a slow run does not delay the schedule (use `protect` to
prevent overlapping runs). Scheduler threads are not daemon threads, so the interpreter keeps running
while a job is scheduled. Pass `daemon=True` to use daemon threads, letting the process exit while jobs
are still scheduled.

As a decorator, a job schedules the decorated function and takes its place. The decorated name then
refers to the job, which can be paused, stopped and queried, and calling it calls the function:

```python
@Cron("0 * * * *", daemon=True)
def hourly_report():
    ...

hourly_report.next_run()  # the job
hourly_report()           # runs the function now, in the calling thread
hourly_report.stop()
```

#### Status

```python
job.next_run(start=None)              # The next run (datetime), or None.
job.next_runs(10, start=None)         # The next 10 runs.
job.previous_runs(10, start=None)     # The 10 previous scheduled runs, most recent first.
job.enumerate(start=None)             # An iterator over the runs after start, with peek() and reset().
job.time_to_next(start=None)          # Time to the next run (timedelta), or None.
job.ms_to_next(start=None)            # Deprecated: the same in milliseconds (int).
job.current_run()                     # When the current (or last) run started.
job.previous_run()                    # When the previous run started.
job.runs_left()                       # Runs left, None for unlimited.

job.match(date)                       # Whether a datetime or ISO 8601 string matches the pattern.

job.is_running()                      # Scheduled, and not paused or stopped.
job.is_stopped()                      # Stopped with stop(), or a scheduled job with no runs left.
job.is_busy()                         # The function is running right now.

job.get_pattern()                     # The original pattern, or None for one-off jobs.
job.once                              # The date of a one-off job, or None. Deprecated: job.get_once().
job.describe()                        # Human readable description of the pattern.
```

A scheduled job stops by itself when it has no runs left: a one-off job after its run, `max_runs`
used up or `stop_at` passed. It is then removed from `scheduled_jobs`, so its name can be used again.
`next_run()` returns `None` both then and for a pattern that never matches, such as `0 0 31 2 *`.
Scheduling a function on a job that never runs warns with `croner.CronWarning`, a `RuntimeWarning`.

`iter(job)` is the same as `job.enumerate()`, so a job can be used directly in a `for` loop or with
`itertools`. Without `stop_at` or `max_runs` the iterator is endless.

#### Control functions

```python
job.trigger()   # Run the function now, in the calling thread.
job.pause()     # Pause.
job.resume()    # Resume.
job.stop()      # Stop permanently. Also removes a named job from scheduled_jobs.
```

#### Dates and time zones

Every method that takes a date accepts a `datetime`, a `date` or an ISO 8601 string.

*   Aware datetimes, and strings with `Z` or an offset, are exact instants.
*   Naive datetimes, dates, and strings without an offset are wall clock times in the job's time zone
    (the `timezone` or `utc_offset` option), or in system local time if neither is set.

Returned datetimes are aware, in the job's time zone (`zoneinfo.ZoneInfo`), so they print in local time
and compare correctly as instants.

> **Note**
> Python subtracts two aware datetimes that share a `tzinfo` as wall clock times, ignoring DST.
> Convert to UTC first, `a.astimezone(timezone.utc) - b.astimezone(timezone.utc)`, to get the real
> time between two runs across a DST change.

#### Options

| Key                  | Default | Type                | Remarks |
|----------------------|---------|---------------------|---------|
| name                 | None    | str                 | Keep a reference to the job in `croner.scheduled_jobs`. The reference is removed on `stop()`. |
| max_runs             | None    | int                 | Maximum number of runs, a whole number >= 0. None for unlimited. |
| catch                | False   | bool \| callable    | Catch errors raised by the function. `True` silently ignores them, a callable is called as `catch(error, job)`. |
| timezone             | None    | str \| tzinfo       | Time zone in Europe/Stockholm format, or a `tzinfo` (`zoneinfo`, `dateutil`, or `pytz`, which is read through `zoneinfo`). |
| utc_offset           | None    | int \| timedelta    | Schedule with a fixed UTC offset, in minutes or as a `timedelta`. This does not take DST into account, you probably want `timezone`. |
| start_at             | None    | datetime \| str     | Earliest run. Inclusive, a run exactly at `start_at` is included. With `interval`, the first run is the first match from `start_at` on, and the interval is counted from there. |
| stop_at              | None    | datetime \| str     | Stop before this date. Exclusive, a run exactly at `stop_at` is not included. Must be after `start_at`. |
| interval             | 0       | int \| timedelta    | Minimum time between runs, in seconds or as a `timedelta`. Counted in elapsed time, so a DST change in between neither shortens nor stretches it. |
| paused               | False   | bool                | Start paused. |
| context              | None    | Any                 | Passed as the second argument to the function. |
| dom_and_dow          | False   | bool                | Combine day-of-month and day-of-week with AND (True) or OR (False). |
| legacy_mode          | -       | bool                | **Deprecated:** use `dom_and_dow`. Inverse of `dom_and_dow`. |
| daemon               | False   | bool                | Run the scheduler and the function in daemon threads, so the process can exit while the job is scheduled. |
| unref                | False   | bool                | **Deprecated:** use `daemon`. Alias of `daemon`. |
| protect              | False   | bool \| callable    | Over-run protection: skip runs while a previous run is still going. A callable is called as `protect(job)` for each skipped run. |
| alternative_weekdays | False   | bool                | Quartz-style weekday numbering (1 = Sunday, 2 = Monday, ..., 7 = Saturday). |
| allow_past           | False   | bool                | Let a one-off job dated in the past run immediately. Otherwise only one dated within the last second does. |
| day_offset           | 0       | int                 | Shift every run by a number of calendar days, to the same wall clock time, e.g. `-1` for the day before each match. The DST rules apply on the day of the run. All methods except `match()`, and `start_at` / `stop_at`, refer to the shifted time. |
| mode                 | "auto"  | str                 | How many fields the pattern has: `"auto"`, `"5-part"`, `"6-part"`, `"7-part"`, `"5-or-6-parts"` or `"6-or-7-parts"`. |
| sloppy_ranges        | False   | bool                | Accept non-standard steps, like `/10`, `5/5` or `30/30` (from 30 to the end of the field). The start must be in the field. By default only `*/step` and `min-max/step` are allowed. |
| fixed_time_rule      | "single-value" | str          | Which jobs are fixed-time jobs in DST handling: `"single-value"`, `"no-wildcard"` or `"all"`. See DST below. |
| loop                 | None    | asyncio event loop  | Run coroutine functions on this loop, see above. |

Invalid patterns and options raise `croner.CronError`, a subclass of `ValueError`. When the error is
about one field of the pattern, `error.field` names it (`"second"`, `"minute"`, `"hour"`, `"day"`,
`"month"`, `"day_of_week"` or `"year"`) and `error.value` is that field as written, otherwise both are
`None`.

To check a pattern without creating a job, for example user input, use `Cron.validate()`. It takes the
same arguments as `Cron()`, ignores `name` and never raises `CronError`. The result is true when the
pattern and options are valid:

```python
Cron.validate("0 0 * * MON-FRI")
# CronValidation(valid=True, message=None, field=None, value=None)
Cron.validate("0 0 32 * *")
# CronValidation(valid=False, message='Invalid value for day: 32 (supported range: 1-31)', field='day', value='32')
if not Cron.validate(text, timezone="Europe/Stockholm"):
    ...
```

#### Pattern

Patterns are based on [Vixie cron](https://en.wikipedia.org/wiki/Cron#CRON_expression), with these extensions:

```
┌──────────────── (optional) second (0 - 59)
│ ┌────────────── minute (0 - 59)
│ │ ┌──────────── hour (0 - 23)
│ │ │ ┌────────── day of month (1 - 31)
│ │ │ │ ┌──────── month (1 - 12, JAN-DEC)
│ │ │ │ │ ┌────── day of week (0 - 6, SUN-SAT)
│ │ │ │ │ │       (0 to 6 are Sunday to Saturday; 7 is Sunday, the same as 0)
│ │ │ │ │ │ ┌──── (optional) year (1 - 9999)
│ │ │ │ │ │ │
* * * * * * *
```

*   **Optional second and year fields**: 6 fields add seconds first, 7 fields also add a year last.
*   **L**: Last day of month, or last occurrence of a weekday. `L` in day-of-month is the last day of the
    month, `LW` the last weekday (Mon-Fri) of the month, and `5#L`, `5L` or `FRI#L` the last Friday of the month.
*   **W**: Nearest weekday. `15W` is the weekday closest to the 15th, never crossing into another month.
*   **#**: Nth occurrence of a weekday. `5#2` is the second Friday, `MON#1` the first Monday of the month.
*   **+**: Prefix the day-of-week field to combine it with day-of-month using AND:
    `0 12 1 * +MON` only runs when the 1st is a Monday.
*   **?**: An alias for `*`. Non-portable, avoid it in patterns meant for other systems.
*   **DST** is handled as in croner (JS) and croner-rust, close to Vixie cron and deviating from OCPS 1.4
    §4.3.1. Jobs are either fixed-time jobs or interval jobs:
    *   **Fixed-time jobs**, by default those with a single value in each of second, minute and hour
        (e.g. `0 30 2 * * *`): a time that occurs twice (fall back) runs once, at the first occurrence. A
        time that doesn't exist (spring forward) runs at the first valid time after the gap, if that date
        still matches the day, month and year fields. When a gap ends at midnight, that is the next day:
        `30 23 * * *` then runs at 00:00, and `30 23 30 * *` skips that month. This holds for gaps of any
        length, such as the day `Pacific/Apia` skipped in 2011. Same as croner-rust; croner (JS) only
        runs it if the end of the gap is on the same day.
    *   **Interval jobs**, all others (e.g. `*/5 * * * *` or `0 30 1,2 * * *`): a time that occurs twice
        runs on both occurrences. A time that doesn't exist is skipped.
    *   The `fixed_time_rule` option decides which jobs are fixed-time jobs. `"single-value"` is the
        default above. With `"no-wildcard"`, a job without a wildcard (`*` or `?`) or step in second,
        minute and hour is a fixed-time job, so lists and ranges like `0 30 1,2 * * *` count too. This is
        closer to Vixie cron, which treats a job as an interval job only when its minute or hour field
        starts with `*`, but unlike Vixie cron a step without `*` (`0 0-23/2 * * *`) still makes an
        interval job. With `"all"`, every job is a fixed-time job, as in croner 2.x and
        `FixedTimeRule::All` in croner-rust (croner for JavaScript has no such value).
    *   `next_run()`, `next_runs()`, `previous_runs()` and `enumerate()` move in real time. They never
        return a time they have passed, and cover the first pass through a repeated hour before the second.
    *   `match()` tests a time against the pattern only, not against these rules. In Europe/Stockholm,
        `30 2 * * *` runs at 03:00 on the day clocks spring forward, but `match()` is False then, and
        `match()` is True for the second 02:30 when clocks fall back, which doesn't run. To check whether
        the job runs at an aware datetime `t`, step back in UTC, not on the wall clock:
        `job.next_run(t.astimezone(timezone.utc) - timedelta(seconds=1)) == t`.
    *   A naive datetime, or a string without an offset, inside a gap or a repeated hour is read as
        Python does, by its `fold` (PEP 495). With `fold=0`, `02:40` in the spring-forward gap in
        Europe/Stockholm is `02:40+01:00`, which is `03:40+02:00`, so
        `Cron("*/30 * * * *", timezone="Europe/Stockholm").next_runs(2, "2025-03-30T02:40")` starts at
        04:00 and skips 03:00 and 03:30. This applies to `start_at`, `stop_at` and `match()` too. Pass an
        aware datetime to avoid the ambiguity.
    *   `interval` is elapsed time, so the day clocks spring forward has only 23 hours. A daily pattern
        with `interval=86400` skips the run after it. Use an interval slightly shorter than the period,
        such as `timedelta(hours=23)`, when it is meant to guard against runs too close together.

By default, day-of-month and day-of-week are combined with OR: `0 20 1 * MON` runs on the 1st of the month
and on Mondays. Use the `+` modifier or `dom_and_dow=True` for AND.

| Field        | Required | Allowed values  | Special characters | Remarks |
|--------------|----------|-----------------|--------------------|---------|
| Seconds      | Optional | 0-59            | * , - / ?          | Defaults to 0 |
| Minutes      | Yes      | 0-59            | * , - / ?          | |
| Hours        | Yes      | 0-23            | * , - / ?          | |
| Day of Month | Yes      | 1-31            | * , - / ? L W      | L = last day, W = nearest weekday |
| Month        | Yes      | 1-12 or JAN-DEC | * , - / ?          | |
| Day of Week  | Yes      | 0-7 or SUN-SAT  | * , - / ? L # +    | 0 and 7 = Sunday, 1-7 = Sunday-Saturday with `alternative_weekdays` |
| Year         | Optional | 1-9999          | * , - /            | Defaults to *. `*/2` matches even years, see below. |

Weekday and month names are case-insensitive, and have to stand alone: `SUN6`, `JANFEB` and `*/FRI` are
errors. `SUN-SUN` is Sunday only. With `alternative_weekdays`, weekdays are 1-7, so `0` and `8` are errors.

In day-of-month, `L` and `LW` are values of their own: `L`, `15,L` or `L,LW` (the last day and the last
weekday). With `alternative_weekdays`, a day-of-week range whose end is before its start wraps around
the week, as in Quartz: `SAT-SUN` is Saturday and Sunday, `FRI-MON` Friday to Monday. These follow
croner-rust; croner (JS) rejects them.

**Nicknames**:

| Nickname               | Same as       |
|------------------------|---------------|
| @yearly / @annually    | `0 0 1 1 *`   |
| @monthly               | `0 0 1 * *`   |
| @weekly                | `0 0 * * 0`   (Sundays, also with `alternative_weekdays`) |
| @daily / @midnight     | `0 0 * * *`   |
| @hourly                | `0 * * * *`   |
| @reboot                | Recognized, but raises `CronError`, since a library can't detect system startup. |

#### OCPS conformance

Croner passes the [OCPS conformance tests](https://github.com/open-source-cron/ocps/blob/main/data/conformance-tests.json),
with these deliberate deviations:

*   **DST**: follows Vixie cron instead of OCPS 1.4 §4.3.1, as described above.
*   **`?`** is accepted in every field, as an alias for `*`. OCPS 1.4 only allows it in day-of-month
    and day-of-week.
*   **Nicknames** are case-insensitive, `@Daily` works. OCPS 1.1 makes them case-sensitive.
*   **`@reboot`** is rejected when the pattern is parsed. OCPS 1.1 accepts it at parse time and lets the
    runtime reject it.
*   **Years**: the supported range is 1-9999, wider than the portable 1970-2199. Wildcard steps in the
    year field count from year 0 (which is never matched itself), so `*/2` matches even years, as OCPS
    requires. Other steps can match other years than counting from 1970 would: `*/4` matches 2024,
    2028, ..., where 1970-2199 gives 2026, 2030, .... Use a range, like `2026-2199/4`, to be portable.

### Pattern objects

`croner.CronPattern` parses a pattern on its own. `job.pattern` is the parsed pattern of a job.

```python
from croner import CronPattern

pattern = CronPattern("0 9-11 * * 1-5")
pattern.values("hour")         # [9, 10, 11]
pattern.values("day_of_week")  # [1, 2, 3, 4, 5]
pattern.is_fixed_time          # False
```

### Command line

`python -m croner` describes a pattern and lists its next runs, handy for checking a pattern before
putting it in a config file:

```console
$ python -m croner "0 9 * * MON-FRI" --timezone Europe/Stockholm -n 3
At 09:00, on Monday, Tuesday, Wednesday, Thursday, and Friday.
2026-11-09T09:00:00+01:00
2026-11-10T09:00:00+01:00
2026-11-11T09:00:00+01:00
```

Use `--start` to list runs after another date, and `--previous` for previous runs.

## Deprecated

These names warn with `DeprecationWarning` since 1.3 and are removed in 2.0, see
[docs/plan-2.0.md](docs/plan-2.0.md):

| Deprecated                         | Use instead                 |
|------------------------------------|-----------------------------|
| `job.ms_to_next()`                 | `job.time_to_next()`        |
| `job.get_once()`                   | `job.once`                  |
| `unref=`, `job.unref`              | `daemon=`, `job.daemon`     |
| `legacy_mode=`                     | `dom_and_dow=`              |
| `kill=True`                        | `job.stop()`                |
| `max_runs=float("inf")`            | `max_runs=None`             |
| `previous_runs(n, reference=...)`  | `previous_runs(n, start=...)` |

## Development

```bash
pip install -e . pytest mypy ruff
python -m pytest
TZ=America/New_York python -m pytest  # jobs without a time zone use system local time
ruff check .
mypy
```

`tools/compare_with_js.py` is a differential test: it runs random patterns, options and dates around DST
changes through croner-py and the JavaScript implementation and compares the results. It needs Node.js
22.6 or newer, see the script for details.

## License

MIT License
