# Changelog

## Unreleased

## 1.4.3

Fixes `previous_runs()` with `start_at` and `interval`, and a named job that failed to schedule (as croner JS 11.2.1-dev).

### Fixed

- With `start_at` and `interval`, `previous_runs()` counted the interval back from the given date and
  returned times the job never ran at: with runs at 01:00, 03:00, 05:00 and 07:00, it gave 06:00, 04:00
  and 02:00 from 08:30, and left out 07:00 from 07:30. It now returns the runs counted from `start_at`, as
  `next_run()` and the scheduler do (as croner JS #550). Without `start_at` nothing changes.
- A named job whose scheduling raised in the constructor or as a decorator, as when warnings are turned
  into errors and the job never runs, kept its name in `scheduled_jobs`, so a new job with that name failed.
  The job is now stopped before the error is raised (as croner JS #549).

## 1.4.2

Fixes `trigger()` with `interval` (as croner JS 11.2.1-dev.3).

### Fixed

- With `interval`, a run started by `trigger()` did not delay a scheduled run that was less than 30
  seconds away, so the two could be closer than the interval: with `interval=10` and a `trigger()`
  7 seconds after a run, the next run came 3 seconds later, while `next_run()` said 10. The interval
  now counts from the manual run right away, as it already did for a run further away (as croner JS
  #551).

## 1.4.1

Brings croner-py up to date with croner (JS) 11.2.1-dev: fixes for `interval` with and without `start_at`,
`next_runs()` after a pause, one-off dates in the same second as `start_at` or `stop_at`, and `describe()`
for steps that do not divide their field. Parsing is about 4x faster.

### Changed

- Parsing is about 4x faster (about 25x for year steps such as `*/2`): wildcards and `*/step` fill the
  field tables with slice assignment instead of a Python loop over the 10000-entry year table. The
  parsed tables are unchanged.

### Fixed

- With `interval` and `start_at`, `next_run()`, `next_runs()`, `time_to_next()` and `enumerate()` from
  a given date counted the interval from that date, and could give times the job never runs at: with
  runs at 01:00, 03:00 and 05:00, `next_run()` from 02:00 gave 04:00. They now count from the last run on
  the `start_at` grid at or before the date, as the scheduler does, and give 03:00. Without `start_at`
  nothing changes (as croner JS #534).
- With `interval` and no `start_at`, `next_run()`, `time_to_next()` and `ms_to_next()` without a date
  counted the interval from now instead of from the last run, so on a running job they gave a later time
  than the job runs at: with `interval=5` and a run at 12:00:00, `next_run()` at 12:00:02 gave 12:00:07
  while the job ran at 12:00:05. They now count from the last run, as the scheduler does. Once that run
  has passed, as when paused, they count from now (as croner JS #542).
- `next_runs(n)` without a date started from the last run instead of from now, so after a pause or a
  long run with `protect` it listed times that had already passed: a job that runs every minute and
  last ran at 12:00 gave 12:01, 12:02 and 12:03 at 12:30, while `next_run()` gave 12:31. It now starts
  from now, like `next_run()` and `enumerate()` (as croner JS #543).
- A one-off date in the same second as a fractional `start_at` could be returned repeatedly by
  `next_runs()` and `enumerate()`: with `start_at` at 12:00:00.300, a job for 12:00:00.700 gave three
  copies of that date. `next_run()` and `time_to_next()` now also return `None` for a date at or after
  it (as croner JS #547).
- A one-off date later in the same second as `stop_at` still ran, although `stop_at` is exclusive: with
  `stop_at` at 12:00:00.300, a job for 12:00:00.700 was returned by `next_run()` and `previous_runs()`
  and ran. A one-off date is now compared with `stop_at` as given, as it already is with `start_at`
  (as croner JS #541).
- `describe()` called a step that does not divide its field a constant interval: `*/21` minutes was
  "At every 21 minutes." although the job runs at minutes 0, 21 and 42, so the gap from :42 to the next
  :00 is 18 minutes. Such steps for seconds, minutes, hours and months now list the values, "At minute
  0, 21, and 42 past every hour." Year steps are unchanged (as croner JS #529 and croner-rust).

## 1.4.0

Brings croner-py up to date with croner (JS) 11.2.0: fixes the scheduler for skipped runs and intervals
over 30 seconds, and rejects out-of-range step starts as OCPS 1.0 requires. Some patterns that parsed
before (`60/5` with `sloppy_ranges`, year steps past 9999) now raise `CronError`; they never matched
anything, or not what they said.

### Fixed

- A job paused, or blocked by `protect`, over a scheduled run could run off-pattern when the next run
  was more than 30 seconds away: `0 * * * * *` paused over a run also ran 30 seconds later. The timer
  now checks against the later of the next run and the run counted from the previous one, and keeps the
  replacement of a skipped run across capped waits. As in croner (JS) #513. (#17)
- A scheduled job with an `interval` longer than 30 seconds and no `start_at` ran late, at the first
  30-second timer wakeup after its run time: `interval=31` or `45` ran every 60 seconds and
  `interval=75` every 90, while `next_runs()` showed the right times. The wait now counts from the
  previous run. As in croner (JS) #510. (#18)
- `previous_runs()` listed the date of a one-off job before `start_at`, although the job never runs and
  `next_run()` returns `None` for it. Such a date is now left out. As in croner (JS). (#19)
- With `sloppy_ranges`, a step whose start is outside the field (`60/5`, `0 24/2 * * *`, `0 0 * * 8/2`, a
  year of `0/2`) gave a field that never matches, or skipped year 0, instead of an error, as OCPS 1.0 requires.
  It now raises `CronError`. `7/2` in day-of-week is `7-7/2`, Sunday only, as in croner-rust and croner-dotnet; it
  never ran. (#21)
- A year step past the last year (`*/10000`, `1-9999/10000`) is now an error, with or without `sloppy_ranges`.
  `*/10000` matched no year and a stepped range only its first year. As in croner (JS) #515. (#21)

## 1.3.0

Brings croner-py up to date with croner (JS) 11.2.0-dev.0 (dev, 2026-12-10), fixes the open croner-py
issues, and starts the deprecations planned for 2.0.

### Added

- `Cron.validate(pattern, **options)` checks a pattern and options without creating a job, as in croner
  (JS). It returns a `CronValidation`, which is true when they are valid, and otherwise holds the
  message `Cron()` raises and, for an error about one field, the field and its value as written. It
  ignores `name`, leaves `scheduled_jobs` alone and never raises `CronError`.
- `CronError` has `field` and `value`: for an error about one field of a pattern, the field
  (`"day"`, `"day_of_week"`, ...) and that field as written. `None` otherwise.
- `loop` option: run coroutine functions on the given `asyncio` event loop, such as the application's,
  instead of a new loop for each run, so they can use what is bound to it. The worker thread waits for
  the run, so `protect`, `catch` and `is_busy()` follow it. (#8)
- Scheduling a function on a job that never runs, such as `0 0 31 2 *`, a one-off date in the past or
  a `stop_at` that has passed, warns with `CronWarning`, a `RuntimeWarning`. (#9)
- `previous_runs()` takes `start`, as `next_runs()` does.

### Changed

- `day_offset` moves runs by calendar days, to the same wall clock time, and the DST rules apply on the
  day of the run. It moved them by 24 hours, so across a DST change runs were an hour off, and a
  spring-forward day got two runs and the next day none: `0 0 * * *` in `Europe/Stockholm` with
  `day_offset=-1` ran at 23:00 on 2025-03-29 instead of 00:00 on 2025-03-30. croner (JS) still adds
  24 hours. (#6)
- A scheduled job that has no runs left (a one-off job that has run, `max_runs` used up or `stop_at`
  passed) is stopped: `is_stopped()` is true, and a named job is removed from `scheduled_jobs`, so its
  name can be used again. As in croner (JS).
- Error messages show the value as written and the supported range: `0 0 32 * *` gives
  `Invalid value for day: 32 (supported range: 1-31)`. Day and month values were off by one
  (`day: 31`), and `32W` was reported as `nearest_weekdays: 31`. (#5)
- `describe()` says "and on" when day-of-month and day-of-week are combined with OR and either names
  several days: `0 0 1 * MON,FRI` is "At 00:00, on day 1, and on Monday and Friday." It was "on day 1
  or Monday and Friday". With AND, several weekdays get "if it is also one of:", as `0 0 1 * +MON,FRI`
  had "(if it is also Monday and Friday)". As in croner (JS).

### Fixed

- A day field whose first list item is `*` is unrestricted, as OCPS 1.0 section 6.1 says, so
  `0 12 *,1 * MON` runs on Mondays only and `0 12 1 * *,MON` on the 1st only. Both ran every day.
  `1,*` and `L,*` stay restricted. As in croner (JS).
- A stepped range raises `CronError` when its upper bound is out of range, also when the step skips
  past it: `50-99/55 * * * *`, `0 0 25-40/20 * *` and `0 0 * * 5-9/5` were accepted. As in croner (JS).
- `interval` with a `start_at` in the past no longer skips the next run when the match after the
  interval is still ahead: `0 0 0 * * *` with `interval=3600` gave the midnight after next.
- `interval` with a `start_at` in the future runs at the first match from `start_at` on. The first run
  was `start_at` itself, even when the pattern does not match it. With a `start_at` in the past, the
  runs are also counted from the first match, not from `start_at`. As in croner (JS).
- `interval` with a `start_at` in the past continues from the last run found instead of walking every
  run since `start_at` on each call. With a 30 day old `start_at` and a 2 second interval, each
  `next_run()` and each scheduled run took about 0.6 seconds. As in croner (JS).
- `is_busy()` and `protect` count the runs in progress. A run that ended cleared them while another run,
  started with `trigger()` or without `protect`, was still going, so `protect` let a scheduled run start
  during it. As in croner (JS).
- Calling `schedule()` again, or from the function itself, replaces the timer instead of adding one, so
  the job no longer runs several times per match. As in croner (JS).

### Deprecated

These warn with `DeprecationWarning` and are removed in 2.0, see `docs/plan-2.0.md`:

- `ms_to_next()`: use `time_to_next()`.
- `get_once()`: use the `once` property.
- The `unref` option and attribute: use `daemon`.
- The `kill` option: call `stop()`.
- `max_runs=float("inf")`: use `max_runs=None`.
- `previous_runs(n, reference=...)`: use `start`.
- `legacy_mode` already warned.

### Tools

- `tools/compare_with_js.py` reports separately where croner-py and croner (JS) differ only by
  `day_offset` in calendar days across a DST change.

## 1.2.1

- `describe()` keeps the bounds of a stepped year range: `2025-2030/2` is described as
  `in year 2025, 2027, and 2029`, and a longer one as `in every 4 years from 2020 through 2100`. It was
  `in year every 2`, as for `*/2`.
- `max_runs` raises `CronError` when it is negative, a bool or not a whole number. `-1` gave a job that
  never ran, and `1.5` and `True` were read as `1`. `0`, a whole float such as `2.0` and `float("inf")`
  are still accepted.
- `stop_at` raises `CronError` when it is not after `start_at`. Such a job never ran.
- README: DST edge cases. `match()` tests the pattern, not whether the job runs; naive times in a gap
  or repeated hour follow `fold`; and a daily pattern with `interval=86400` skips the run after spring
  forward.

## 1.2.0

Brings croner-py up to date with croner (JS) 11.0.1, plus the fixes on its dev branch since, and croner-rust 5.0.1.

- `fixed_time_rule` option, which decides which jobs are fixed-time jobs in DST handling. The default,
  `"single-value"`, is unchanged. With `"no-wildcard"`, a job without a wildcard (`*` or `?`) or step in
  second, minute and hour is a fixed-time job, so `30 2,14 * * *` runs at the end of a DST gap and once
  in a repeated hour, close to Vixie cron. With `"all"`, every job is a fixed-time job, as in croner 2.x.
  `"single-value"` and `"no-wildcard"` match `fixedTimeRule` in croner (JS), and all three match
  `FixedTimeRule` in croner-rust. Also a `CronPattern` argument.
- The `interval` option counts elapsed time, so a DST change in between no longer shortens or stretches
  it. Before, the interval was added to the wall clock: after a spring forward the next run could come
  minutes after the last one, in a repeated hour the interval was ignored, and a 24 hour interval gave 23
  or 25 hours. As in croner (JS) 11.0.1.
- `previous_runs()` includes a run earlier in the same second as a reference with a fraction of a second,
  so `* * * * * *` from `00:00:05.500` returns `00:00:05` first. With `interval`, also of one second, that
  run is too close to the reference and is not returned.
- A month or day name has to stand alone. It was replaced by its number wherever it was, so `SUN6` meant
  `6`, `JANFEB` meant `12` and `*/FRI` meant `*/5`. These patterns raise `CronError` now.
- `SUN-SUN` matches Sundays only. It was read as `0-7` and matched every day.
- With `alternative_weekdays=True`, day-of-week `8` raises `CronError`. It was read as Sunday. Quartz
  weekdays are 1-7.
- `L` and `LW` in day-of-month have to be values of their own. An `L` anywhere else in the field was
  dropped, so `5L` meant the 5th and the last day; it raises `CronError` now.
- `LW` can be in a day-of-month list, as in croner-rust: `L,LW` is the last day and the last weekday,
  `1W,15W,LW` three days a month. It raised `CronError`.
- With `alternative_weekdays=True`, a day-of-week range whose end is before its start wraps around the
  week, as in Quartz and croner-rust: `SAT-SUN` is Saturday and Sunday, `FRI-MON` Friday to Monday, and
  `FRI-TUE/2` Friday, Sunday and Tuesday. These raised `CronError`, since Sunday is 1 in that mode.
- A fixed-time job in a DST gap runs at the end of the gap if that date matches the day, month and year
  fields, as in croner-rust. Before, it had to be the same day, so a gap that ends at midnight dropped the
  run: `30 23 * * *` in `America/Nuuk` had no run on 2024-03-30, and `0 12 * * *` in `Pacific/Apia` none
  for the day Samoa skipped in 2011. They now run at 00:00 the next day.
- An nth weekday with more than one `#` or nothing after it (`5##2`, `5#`) raises an error that says so.
- `describe()` calls a stepped field "every N" only when it holds the values of `*/N`, as in croner-rust.
  `0-10/2 * * * *` was "At every 2 minutes.", and `*/15,7 * * * *` dropped the 7. In the month field,
  `0 0 * 6-12/2 *` is now "in June, August, October, and December".
- `tools/compare_with_js.py` also covers `interval` across DST changes, `fixed_time_rule`,
  `alternative_weekdays` and the patterns above. It reports separately where croner-py follows
  croner-rust instead of croner (JS).

## 1.1.0

More Pythonic APIs. Everything from 1.0 keeps working.

- The decorator returns the job instead of the function, so `@Cron(...)` gives a name to pause, stop
  and query the job by. Calling the job calls the function, and it carries the function's `__name__`,
  `__doc__` and `__wrapped__`.
- `time_to_next()` returns the time to the next run as a `timedelta`. `ms_to_next()` remains.
- `once` property, the same as `get_once()`.
- `daemon` option, an alias of `unref`, and a `daemon` attribute.
- `interval` and `utc_offset` accept a `timedelta`. Values that are not whole seconds (or minutes)
  raise `CronError` instead of being truncated.
- `datetime.timezone` fixed offsets passed as `timezone` skip the DST checks.
- `CronPattern` objects compare equal when they match the same times: `CronPattern("@daily") ==
  CronPattern("0 0 * * *")`. They are hashable.
- `python -m croner PATTERN` describes a pattern and lists its next or previous runs.
- Error messages name the Python options (`utc_offset`, `day_offset`, `day_of_week`), without the
  `CronOptions:` / `CronPattern:` / `CronDate:` prefixes.
- Passes `mypy --strict`. Linting with ruff and type checking with mypy run in CI.

## 1.0.1

- Fixed `pytz` time zones passed as `timezone`. They were used without `localize()`, which gives
  local mean time, so `0 12 * * *` in `pytz.timezone("Europe/Stockholm")` ran at 13:07. They are now
  read through `zoneinfo`.
- Fixed `@weekly` with `alternative_weekdays=True` raising `CronError`. It runs on Sundays, like
  croner-rust.
- `interval` with a `start_at` far in the past is much faster: the runs since `start_at` are no longer
  walked one by one on days without a DST change. A year of runs every other second took about a
  minute and a half, now under two seconds. The runs are the same.
- Documented the deviations from OCPS, and how wildcard steps in the year field count.

## 1.0.0

First release. A Python port of [croner](https://github.com/hexagon/croner) (JavaScript) and
[croner-rust](https://github.com/hexagon/croner-rust).

- Parse and evaluate cron patterns following OCPS 1.0 - 1.4: optional seconds and years, `L`, `LW`, `W`,
  `#`, `+`, `?`, month and weekday names, nicknames, Quartz-style weekdays, field count modes and
  sloppy ranges.
- `next_run()`, `next_runs()`, `previous_runs()`, `enumerate()`, `ms_to_next()` and `match()`, in any
  IANA time zone, a fixed UTC offset or system local time, with the same DST handling as croner (JS)
  and croner-rust.
- Scheduling in threads, with `max_runs`, `interval`, `start_at`, `stop_at`, `day_offset`, `protect`,
  `catch`, `context`, `paused`, `unref`, one-off dates, named jobs and coroutine functions.
- `describe()` for human readable descriptions.
- No dependencies.
