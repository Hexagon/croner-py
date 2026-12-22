from datetime import datetime, timezone

import pytest

from croner import Cron, CronError, CronPattern
from croner._pattern import FIXED_TIME_RULES, LAST_OCCURRENCE, OCCURRENCE_BITMASKS

UTC = timezone.utc
REF = "2024-01-01T00:00:00Z"  # a Monday


def runs(pattern, n=3, ref=REF, **kw):
    kw.setdefault("timezone", "UTC")
    return [d.strftime("%Y-%m-%d %H:%M:%S") for d in Cron(pattern, **kw).next_runs(n, ref)]


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "* * * *",
        "* * * * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "* * 32 * *",
        "* * 0 * *",
        "* * * 13 *",
        "* * * 0 *",
        "* * * * 8",
        "* * * * * * 0",
        "* * * * * * 10000",
        "a * * * *",
        "*/0 * * * *",
        "*/61 * * * *",
        "5-1 * * * *",
        "1-2-3 * * * *",
        "0/10 * * * *",
        "/10 * * * *",
        "* * * * +",
        "* * 15W-20 * *",
        "* * W * *",
        "1W * * * *",
        "* * * * 1#6",
        "* * * * 1#0",
        "* 1#1 * * *",
        "@reboot",
        "@foo",
        "1, * * * *",
    ],
)
def test_invalid_patterns(pattern):
    with pytest.raises(CronError):
        Cron(pattern)


def test_cron_error_is_value_error():
    assert issubclass(CronError, ValueError)


def test_five_six_seven_parts():
    assert runs("*/30 * * * *", 2) == ["2024-01-01 00:30:00", "2024-01-01 01:00:00"]
    assert runs("*/30 * * * * *", 2) == ["2024-01-01 00:00:30", "2024-01-01 00:01:00"]
    assert runs("0 0 0 1 1 * 2030", 2) == ["2030-01-01 00:00:00"]


def test_whitespace_and_tabs():
    assert runs("0\t12   * * *", 1) == ["2024-01-01 12:00:00"]


@pytest.mark.parametrize(
    "nickname,expected",
    [
        ("@yearly", "2025-01-01 00:00:00"),
        ("@annually", "2025-01-01 00:00:00"),
        ("@monthly", "2024-02-01 00:00:00"),
        ("@weekly", "2024-01-07 00:00:00"),
        ("@daily", "2024-01-02 00:00:00"),
        ("@midnight", "2024-01-02 00:00:00"),
        ("@hourly", "2024-01-01 01:00:00"),
        ("@HOURLY", "2024-01-01 01:00:00"),
    ],
)
def test_nicknames(nickname, expected):
    assert runs(nickname, 1) == [expected]


def test_weekly_with_alternative_weekdays():
    # Sunday is 1 with Quartz-style weekdays, @weekly still runs on Sundays
    assert runs("@weekly", 2, alternative_weekdays=True) == [
        "2024-01-07 00:00:00",
        "2024-01-14 00:00:00",
    ]


def test_names_are_case_insensitive():
    assert runs("0 0 * jan,Feb mon", 2) == ["2024-01-08 00:00:00", "2024-01-15 00:00:00"]
    assert runs("0 0 * * FRI-SUN", 3) == [
        "2024-01-05 00:00:00",
        "2024-01-06 00:00:00",
        "2024-01-07 00:00:00",
    ]


def test_sunday_as_7():
    assert runs("0 0 * * 7", 1) == runs("0 0 * * 0", 1) == ["2024-01-07 00:00:00"]
    assert runs("0 0 * * 5-7", 3) == [
        "2024-01-05 00:00:00",
        "2024-01-06 00:00:00",
        "2024-01-07 00:00:00",
    ]


def test_question_mark_is_wildcard():
    assert runs("0 0 ? * MON", 1) == ["2024-01-08 00:00:00"]
    assert runs("? 0 0 ? * ?", 1) == runs("* 0 0 * * *", 1)


def test_ranges_and_steps():
    assert runs("0 0 10-20/5 * * *", 4) == [
        "2024-01-01 10:00:00",
        "2024-01-01 15:00:00",
        "2024-01-01 20:00:00",
        "2024-01-02 10:00:00",
    ]
    assert runs("0 0 0 */10 * *", 4) == [
        "2024-01-11 00:00:00",
        "2024-01-21 00:00:00",
        "2024-01-31 00:00:00",
        "2024-02-01 00:00:00",
    ]


def test_sloppy_ranges():
    assert runs("5/20 * * * * *", 3, sloppy_ranges=True) == [
        "2024-01-01 00:00:05",
        "2024-01-01 00:00:25",
        "2024-01-01 00:00:45",
    ]
    assert runs("/30 * * * * *", 2, sloppy_ranges=True) == [
        "2024-01-01 00:00:30",
        "2024-01-01 00:01:00",
    ]


def test_last_day_of_month():
    assert runs("0 0 L * *", 3) == [
        "2024-01-31 00:00:00",
        "2024-02-29 00:00:00",
        "2024-03-31 00:00:00",
    ]
    assert runs("0 0 L 2 *", 2) == ["2024-02-29 00:00:00", "2025-02-28 00:00:00"]


def test_last_weekday_of_month():
    # 2024-03-31 is a Sunday, 2024-08-31 is a Saturday
    assert runs("0 0 LW * *", 8) == [
        "2024-01-31 00:00:00",
        "2024-02-29 00:00:00",
        "2024-03-29 00:00:00",
        "2024-04-30 00:00:00",
        "2024-05-31 00:00:00",
        "2024-06-28 00:00:00",
        "2024-07-31 00:00:00",
        "2024-08-30 00:00:00",
    ]


def test_nearest_weekday():
    # 2024-06-01 is a Saturday -> Monday 3rd, 2024-09-01 is a Sunday -> Monday 2nd
    assert runs("0 0 1W 6 *", 1) == ["2024-06-03 00:00:00"]
    assert runs("0 0 1W 9 *", 1) == ["2024-09-02 00:00:00"]
    # 2024-06-15 is a Saturday -> Friday 14th, 2024-09-15 is a Sunday -> Monday 16th
    assert runs("0 0 15W 6 *", 1) == ["2024-06-14 00:00:00"]
    assert runs("0 0 15W 9 *", 1) == ["2024-09-16 00:00:00"]
    # 2024-03-31 is a Sunday -> Friday 29th, it doesn't cross into April
    assert runs("0 0 31W 3 *", 1) == ["2024-03-29 00:00:00"]


def test_nth_weekday():
    assert runs("0 0 * * FRI#2", 2) == ["2024-01-12 00:00:00", "2024-02-09 00:00:00"]
    # REF is Monday 2024-01-01 00:00, which is excluded
    assert runs("0 0 * * 1#1", 2) == ["2024-02-05 00:00:00", "2024-03-04 00:00:00"]
    assert runs("0 0 * * 5#L", 2) == ["2024-01-26 00:00:00", "2024-02-23 00:00:00"]
    assert runs("0 0 * * 5L", 2) == runs("0 0 * * 5#L", 2)
    assert runs("0 0 * * FRI#L", 2) == runs("0 0 * * 5#L", 2)
    assert runs("0 0 * * 5-6#L", 2) == ["2024-01-26 00:00:00", "2024-01-27 00:00:00"]
    assert runs("0 0 * * 2#5", 2) == ["2024-01-30 00:00:00", "2024-04-30 00:00:00"]


def test_dom_dow_or_by_default():
    assert runs("0 0 13 * FRI", 3) == [
        "2024-01-05 00:00:00",
        "2024-01-12 00:00:00",
        "2024-01-13 00:00:00",
    ]


def test_dom_dow_and():
    expected = ["2024-09-13 00:00:00", "2024-12-13 00:00:00"]
    assert runs("0 0 13 * FRI", 2, dom_and_dow=True) == expected
    assert runs("0 0 13 * +FRI", 2) == expected
    with pytest.deprecated_call():
        assert runs("0 0 13 * FRI", 2, legacy_mode=False) == expected


def test_alternative_weekdays():
    assert runs("0 0 * * 1", 1, alternative_weekdays=True) == ["2024-01-07 00:00:00"]
    assert runs("0 0 * * 2-6", 1, alternative_weekdays=True) == ["2024-01-02 00:00:00"]
    assert runs("0 0 * * MON", 1, alternative_weekdays=True) == ["2024-01-08 00:00:00"]
    with pytest.raises(CronError):
        Cron("0 0 * * 0", alternative_weekdays=True)


def test_year_field():
    assert runs("0 0 0 29 2 * 2025-2029", 2) == ["2028-02-29 00:00:00"]
    assert runs("0 0 0 1 1 * */4", 2) == ["2028-01-01 00:00:00", "2032-01-01 00:00:00"]
    assert Cron("0 0 0 1 1 * 2020").next_run() is None


def test_impossible_pattern_returns_none():
    assert Cron("0 0 30 2 *").next_run() is None
    assert Cron("0 0 31 4 *").previous_runs(1) == []


@pytest.mark.parametrize(
    "mode,ok,bad",
    [
        ("5-part", "* * * * *", "* * * * * *"),
        ("6-part", "* * * * * *", "* * * * *"),
        ("7-part", "* * * * * * *", "* * * * * *"),
        ("5-or-6-parts", "* * * * * *", "* * * * * * *"),
        ("6-or-7-parts", "* * * * * * *", "* * * * *"),
    ],
)
def test_modes(mode, ok, bad):
    Cron(ok, mode=mode)
    with pytest.raises(CronError):
        Cron(bad, mode=mode)


def test_invalid_mode():
    with pytest.raises(CronError):
        Cron("* * * * *", mode="8-part")


def test_fixed_time_detection():
    assert CronPattern("0 30 2 * * *").is_fixed_time
    assert not CronPattern("0 30 1,2 * * *").is_fixed_time
    assert not CronPattern("0 */30 2 * * *").is_fixed_time
    assert not CronPattern("* 30 2 * * *").is_fixed_time


def test_pattern_values():
    p = CronPattern("0 9-11 * * 1-5")
    assert p.values("hour") == [9, 10, 11]
    assert p.values("day_of_week") == [1, 2, 3, 4, 5]
    assert p.values("month") == list(range(1, 13))


def test_match():
    job = Cron("0 0 12 * * MON", timezone="UTC")
    assert job.match("2024-01-01T12:00:00Z")
    assert job.match(datetime(2024, 1, 1, 12, 0, 0, 500000, tzinfo=UTC))
    assert not job.match("2024-01-01T12:00:01Z")
    assert not job.match("2024-01-02T12:00:00Z")
    assert Cron("0 0 0 * * * 2024", timezone="UTC").match("2024-05-01T00:00:00Z")
    assert not Cron("0 0 0 * * * 2024", timezone="UTC").match("2025-05-01T00:00:00Z")
    assert Cron("0 0 L * *", timezone="UTC").match("2024-02-29T00:00:00Z")


@pytest.mark.parametrize(
    "pattern,expected",
    [
        ("* * * * *", "Every minute."),
        ("*/15 * * * *", "At every 15 minutes."),
        ("0 * * * *", "At minute 0 past every hour."),
        ("0 14 * * *", "At 14:00."),
        ("2,4,6 * * * *", "At minute 2, 4, and 6 past every hour."),
        ("0 0-6 * * *", "At minute 0, of hour 0-6."),
        ("0 */2 * * *", "At minute 0, of every 2 hours."),
        ("* 0 * * *", "Every minute past hour 0."),
        ("* 0,12 * * *", "Every minute past hour 0 and 12."),
        ("*/10 * * * * *", "At every 10 seconds."),
        ("30 0 14 * * *", "At 14:00:30."),
        ("10-20 0 14 * * *", "At 14:00, at second 10-20."),
        ("* * 0 * * *", "Every second past hour 0."),
        ("0 0 0 1 1 * 2025", "At 00:00, on day 1, in January, in year 2025."),
        ("0 0 0 1 1 * 2025-2030", "At 00:00, on day 1, in January, in year 2025-2030."),
        ("0 12 * * MON-FRI", "At 12:00, on Monday, Tuesday, Wednesday, Thursday, and Friday."),
        ("0 0 L * *", "At 00:00, on the last day of the month."),
        ("0 0 15W * *", "At 00:00, on the weekday nearest day 15."),
        ("0 0 * * 5#L", "At 00:00, on the last Friday of the month."),
        ("0 0 * * MON#2", "At 00:00, on the 2nd Monday of the month."),
        ("0 0 1 * +MON", "At 00:00, on day 1 (if it is also Monday)."),
        ("0 0 1 * MON", "At 00:00, on day 1 or Monday."),
        # AND with several weekdays: a day is only one of them
        ("0 0 1 * +MON,FRI", "At 00:00, on day 1 (if it is also one of: Monday and Friday)."),
        (
            "0 0 1 * +MON-FRI",
            "At 00:00, on day 1 (if it is also one of: Monday, Tuesday, Wednesday, Thursday, and Friday).",
        ),
        # OR with several days on either side: "and on", not "or"
        ("0 0 1 * MON,FRI", "At 00:00, on day 1, and on Monday and Friday."),
        ("0 0 1,15 * MON", "At 00:00, on day 1 and 15, and on Monday."),
        ("0 0 1 * MON#2,FRI#2", "At 00:00, on day 1, and on the 2nd Monday and Friday of the month."),
        ("0 0 L * FRI", "At 00:00, on the last day of the month or Friday."),
        ("0 0 LW * *", "At 00:00, on the last weekday of the month."),
        # "every N" only for the values of */N, as in croner-rust
        ("0-10/2 * * * *", "At minute 0, 2, 4, 6, 8, and 10 past every hour."),
        ("*/15,7 * * * *", "At minute 0, 7, 15, 30, and 45 past every hour."),
        ("0-59/15 * * * *", "At every 15 minutes."),
        ("0 0 * 6-12/2 *", "At 00:00, in June, August, October, and December."),
        ("0 0 * */3 *", "At 00:00, in every 3 months."),
        ("0 0 * 1-12/3 *", "At 00:00, in every 3 months."),
        # A step that does not divide its field is not a constant interval: */21 minutes runs at
        # 0, 21 and 42, and the gap from :42 to the next :00 is 18 minutes (as croner JS #529)
        ("*/21 * * * *", "At minute 0, 21, and 42 past every hour."),
        ("*/59 * * * *", "At minute 0 and 59 past every hour."),
        ("*/7 * * * * *", "At second 0, 7, 14, 21, 28, 35, 42, 49, and 56."),
        ("0 */5 * * *", "At minute 0, of hour 0, 5, 10, 15, and 20."),
        ("0 0 1 */5 *", "At 00:00, on day 1, in January, June, and November."),
        ("0 0 1 */11 *", "At 00:00, on day 1, in January and December."),
        ("*/30 * * * *", "At every 30 minutes."),
        ("0 */6 * * *", "At minute 0, of every 6 hours."),
        ("0 0 0 1 1 * */11", "At 00:00, on day 1, in January, in year every 11."),
        ("0 0 0 1 1 * */2", "At 00:00, on day 1, in January, in year every 2."),
        ("0 0 0 1 1 * 2-9999/2", "At 00:00, on day 1, in January, in year every 2."),
        # A stepped year range keeps its bounds
        ("0 0 0 1 1 * 2025-2030/2", "At 00:00, on day 1, in January, in year 2025, 2027, and 2029."),
        (
            "0 0 0 1 1 * 2020-2100/4",
            "At 00:00, on day 1, in January, in every 4 years from 2020 through 2100.",
        ),
        (
            "0 0 0 1 1 * 2025-2035/2,2040",
            "At 00:00, on day 1, in January, in year 2025, 2027, 2029, 2031, 2033, 2035, and 2040.",
        ),
    ],
)
def test_describe(pattern, expected):
    assert Cron(pattern).describe() == expected


@pytest.mark.parametrize(
    "pattern",
    ["0 0 * * SUN6", "0 0 * JANFEB *", "0 0 * * */FRI", "0 0 * * 5#FRI", "0 0 * DEC1 *", "0 0 * * MONTUE"],
)
def test_names_have_to_stand_alone(pattern):
    with pytest.raises(CronError, match="has to stand alone"):
        CronPattern(pattern)


def test_names_next_to_modifiers_and_ranges():
    assert CronPattern("0 0 * * FRIL").day_of_week[5] == LAST_OCCURRENCE
    assert CronPattern("0 0 * * FRI#2").day_of_week[5] == OCCURRENCE_BITMASKS[1]
    assert CronPattern("0 0 * * MON-FRI/2").values("day_of_week") == [1, 3, 5]
    assert CronPattern("0 0 * JAN,FEB *").values("month") == [1, 2]
    assert CronPattern("0 0 * * fri-sun").values("day_of_week") == [0, 5, 6]


@pytest.mark.parametrize("pattern", ["0 0 * * SUN-SUN", "0 0 * * sun-sun", "0 0 * * SUN-SUN/2"])
def test_sun_sun_is_sunday_only(pattern):
    assert CronPattern(pattern).values("day_of_week") == [0]
    assert runs(pattern, ref="2025-01-01T00:00:00Z") == [
        "2025-01-05 00:00:00",
        "2025-01-12 00:00:00",
        "2025-01-19 00:00:00",
    ]


def test_ranges_ending_on_sunday_are_unchanged():
    assert CronPattern("0 0 * * SAT-SUN").values("day_of_week") == [0, 6]
    assert CronPattern("0 0 * * 0-SUN").values("day_of_week") == list(range(7))
    assert CronPattern("0 0 * * 0-7").values("day_of_week") == list(range(7))


@pytest.mark.parametrize(
    "pattern,expected",
    [
        ("0 0 * * SAT-SUN", [0, 6]),
        ("0 0 * * 7-1", [0, 6]),
        ("0 0 * * MON-SUN", list(range(7))),
        ("0 0 * * FRI-MON", [0, 1, 5, 6]),
        ("0 0 * * FRI-TUE/2", [0, 2, 5]),
        ("0 0 * * SUN-SAT", list(range(7))),
    ],
)
def test_quartz_ranges_wrap_around_the_week(pattern, expected):
    # As in Quartz and croner-rust
    assert CronPattern(pattern, alternative_weekdays=True).values("day_of_week") == expected


def test_quartz_wrapping_range_runs():
    assert runs("0 0 * * FRI-TUE/2", 3, "2025-01-01T00:00:00Z", alternative_weekdays=True) == [
        "2025-01-03 00:00:00",
        "2025-01-05 00:00:00",
        "2025-01-07 00:00:00",
    ]
    assert CronPattern("0 0 * * FRI-SUN#2", alternative_weekdays=True).day_of_week == [2, 0, 0, 0, 0, 2, 2]


@pytest.mark.parametrize("pattern", ["0 0 * * SAT-SUN", "0 0 * * 5-1", "0 0 * * FRI-TUE/2"])
def test_standard_ranges_do_not_wrap(pattern):
    if pattern == "0 0 * * SAT-SUN":
        assert CronPattern(pattern).values("day_of_week") == [0, 6]  # SUN is 7 here
        return
    with pytest.raises(CronError, match="larger than"):
        CronPattern(pattern)


@pytest.mark.parametrize("pattern", ["0 0 * * 8", "0 0 * * 1-8", "0 0 * * 0"])
def test_quartz_weekdays_are_1_to_7(pattern):
    with pytest.raises(CronError, match="day_of_week"):
        CronPattern(pattern, alternative_weekdays=True)
    assert CronPattern("0 0 * * 1-7", alternative_weekdays=True).values("day_of_week") == list(range(7))
    assert CronPattern("0 0 * * 7", alternative_weekdays=True).values("day_of_week") == [6]


@pytest.mark.parametrize(
    "pattern", ["0 0 5L * *", "0 0 L5 * *", "0 0 LL * *", "0 0 1,5L * *", "0 0 L, * *", "0 0 LW-5 * *", "0 0 5LW * *"]
)
def test_l_is_a_value_of_its_own_in_day_of_month(pattern):
    with pytest.raises(CronError, match="L and LW have to be values of their own"):
        CronPattern(pattern)


def test_lw_in_a_list():
    # As in croner-rust: L and LW keep both meanings in a list
    p = CronPattern("0 0 L,LW * *")
    assert p.last_day_of_month and p.last_weekday
    # May 2025 ends on a Saturday: the last weekday is Friday the 30th
    assert runs("0 0 L,LW * *", ref="2025-05-01T00:00:00Z") == [
        "2025-05-30 00:00:00",
        "2025-05-31 00:00:00",
        "2025-06-30 00:00:00",
    ]
    assert runs("0 0 lw,l * *", ref="2025-05-01T00:00:00Z") == runs("0 0 L,LW * *", ref="2025-05-01T00:00:00Z")
    assert runs("0 0 1W,15W,LW * *", ref="2025-01-01T00:00:00Z") == [
        "2025-01-15 00:00:00",
        "2025-01-31 00:00:00",
        "2025-02-03 00:00:00",
    ]
    p = CronPattern("0 0 LW * *")
    assert p.last_weekday and not p.last_day_of_month


def test_l_in_a_list():
    p = CronPattern("0 0 15,L * *")
    assert p.values("day") == [15]
    assert p.last_day_of_month


@pytest.mark.parametrize("pattern", ["0 0 * * 5##2", "0 0 * * 5#", "0 0 * * 5#1#2"])
def test_illegal_nth_weekday(pattern):
    with pytest.raises(CronError, match="illegal nth weekday"):
        CronPattern(pattern)


@pytest.mark.parametrize(
    "pattern,single_value,no_wildcard",
    [
        ("30 2 * * *", True, True),
        ("0 30 2 * * *", True, True),
        ("30 2,14 * * *", False, True),
        ("0-30 2 * * *", False, True),
        ("0 0-23/2 * * *", False, False),
        ("*/30 2 * * *", False, False),
        ("30 * * * *", False, False),
        ("30 ? * * *", False, False),
        ("* 30 2 * * *", False, False),
    ],
)
def test_fixed_time_rule(pattern, single_value, no_wildcard):
    assert CronPattern(pattern).is_fixed_time is single_value
    assert CronPattern(pattern, fixed_time_rule="single-value").is_fixed_time is single_value
    assert CronPattern(pattern, fixed_time_rule="no-wildcard").is_fixed_time is no_wildcard
    assert CronPattern(pattern, fixed_time_rule="all").is_fixed_time
    assert Cron(pattern, fixed_time_rule="no-wildcard").fixed_time_rule == "no-wildcard"


def test_fixed_time_rule_is_validated():
    with pytest.raises(CronError, match="fixed_time_rule"):
        CronPattern("* * * * *", fixed_time_rule="vixie")
    with pytest.raises(CronError, match="fixed_time_rule"):
        Cron("* * * * *", fixed_time_rule="vixie")
    assert FIXED_TIME_RULES == ("single-value", "no-wildcard", "all")


# ------------------------------------------------- first list item wildcard (OCPS 1.0 6.1)


def test_day_field_with_wildcard_first_is_unrestricted():
    ref = "2026-12-01T00:00:00Z"
    mondays = ["2026-12-07 12:00:00", "2026-12-14 12:00:00", "2026-12-21 12:00:00"]
    firsts = ["2026-12-01 12:00:00", "2027-01-01 12:00:00", "2027-02-01 12:00:00"]
    every_day = ["2026-12-01 12:00:00", "2026-12-02 12:00:00", "2026-12-03 12:00:00"]
    # Only day-of-week restricts the days
    assert runs("0 12 *,1 * MON", ref=ref) == mondays
    assert runs("0 12 ?,1 * MON", ref=ref) == mondays
    # Only day-of-month restricts the days
    assert runs("0 12 1 * *,MON", ref=ref) == firsts
    # A wildcard later in the list leaves the field restricted, so OR applies
    assert runs("0 12 1,* * MON", ref=ref) == every_day
    assert runs("0 12 L,* * MON", ref=ref) == every_day
    assert runs("0 12 1 * MON,*", ref=ref) == every_day


# ------------------------------------------------------ stepped range bounds


@pytest.mark.parametrize(
    "pattern,options",
    [
        ("50-99/55 * * * *", {}),
        ("1-60/60 * * * *", {}),
        ("50-99/55 * * * * *", {}),
        ("0 20-35/20 * * *", {}),
        ("0 1-24/24 * * *", {}),
        ("0 0 25-40/20 * *", {}),
        ("0 0 2-32/31 * *", {}),
        ("0 0 1 10-15/10 *", {}),
        ("0 0 1 2-13/12 *", {}),
        ("0 0 * * 5-9/5", {}),
        ("0 0 0 1 1 * 9999-10005/10", {}),
        ("0 0 * * 7-8/2", {"alternative_weekdays": True}),
    ],
)
def test_stepped_range_upper_bound_is_checked(pattern, options):
    with pytest.raises(CronError, match="Invalid value"):
        CronPattern(pattern, **options)


def test_stepped_range_valid_bounds_still_work():
    assert runs("0 0 * * 5-7/3", n=2) == ["2024-01-05 00:00:00", "2024-01-12 00:00:00"]
    assert runs("0 0 * * SAT-SUN/2", n=1, alternative_weekdays=True) == ["2024-01-06 00:00:00"]


# ------------------------------------------------------------ error messages


@pytest.mark.parametrize(
    "pattern,options,message,field,value",
    [
        ("* * 32 * *", {}, "Invalid value for day: 32 (supported range: 1-31)", "day", "32"),
        ("* * 0 * *", {}, "Invalid value for day: 0 (supported range: 1-31)", "day", "0"),
        ("* * 1-32 * *", {}, "Invalid value for day: 32 (supported range: 1-31)", "day", "1-32"),
        ("* * 5,32 * *", {}, "Invalid value for day: 32 (supported range: 1-31)", "day", "5,32"),
        ("* * 32W * *", {}, "Invalid value for day: 32W (supported range: 1-31)", "day", "32W"),
        ("* * 0W * *", {}, "Invalid value for day: 0W (supported range: 1-31)", "day", "0W"),
        ("* * W * *", {}, "day is not a number: 'W'", "day", "W"),
        ("* * * 13 *", {}, "Invalid value for month: 13 (supported range: 1-12)", "month", "13"),
        ("* * * 0 *", {}, "Invalid value for month: 0 (supported range: 1-12)", "month", "0"),
        ("60 * * * *", {}, "Invalid value for minute: 60 (supported range: 0-59)", "minute", "60"),
        ("0 0 24 * * *", {}, "Invalid value for hour: 24 (supported range: 0-23)", "hour", "24"),
        ("* * * * 8", {}, "Invalid value for day_of_week: 8 (supported range: 0-7)", "day_of_week", "8"),
        (
            "* * * * 8",
            {"alternative_weekdays": True},
            "Invalid value for day_of_week: 8 (supported range: 1-7)",
            "day_of_week",
            "8",
        ),
        (
            "0 0 0 1 1 * 10000",
            {},
            "Invalid value for year: 10000 (supported range: 1-9999)",
            "year",
            "10000",
        ),
        ("* * 5L * *", {}, "L and LW have to be values of their own", "day", "5L"),
        ("* * * JANX *", {}, "has to stand alone", "month", "JANX"),
        ("* * * * +", {}, "cannot be empty after '+'", "day_of_week", "+"),
        ("* * * * x", {}, "illegal characters", "day_of_week", "x"),
        ("* * ? * 5#6", {}, "nth weekday out of range", "day_of_week", "5#6"),
    ],
)
def test_errors_name_the_field_and_value_as_written(pattern, options, message, field, value):
    with pytest.raises(CronError) as info:
        CronPattern(pattern, **options)
    assert message in str(info.value)
    assert info.value.field == field
    assert info.value.value == value


@pytest.mark.parametrize("pattern", ["* * * *", "@reboot", "* * * * * * * *"])
def test_errors_about_the_whole_pattern_have_no_field(pattern):
    with pytest.raises(CronError) as info:
        CronPattern(pattern)
    assert info.value.field is None
    assert info.value.value is None


def test_describe_and_with_several_nth_weekdays():
    assert Cron("0 0 1 * MON#2,FRI#2", dom_and_dow=True).describe() == (
        "At 00:00, on day 1 (if it is also one of: the 2nd Monday and Friday of the month)."
    )


@pytest.mark.parametrize(
    ("pattern", "options"),
    [
        ("60/5 * * * * *", {}),
        ("60/5 * * * *", {}),
        ("0 24/2 * * *", {}),
        ("0 0 32/5 * *", {}),
        ("0 0 1 13/2 *", {}),
        ("0 0 * * 8/2", {}),
        ("0 0 * * 8/2", {"alternative_weekdays": True}),
        ("0 0 0 1 1 * 0/2", {}),
        ("0 0 0 1 1 * 10000/2", {}),
    ],
)
def test_sloppy_step_start_outside_the_field_raises(pattern, options):
    # OCPS 1.0: every value must be in the field. These gave a field that never matches.
    with pytest.raises(CronError):
        Cron(pattern, sloppy_ranges=True, **options)
    assert not Cron.validate(pattern, sloppy_ranges=True, **options)


def test_sloppy_step_from_sunday_as_7():
    # 7/2 is 7-7/2: Sunday only, as in croner-rust and croner-dotnet
    assert runs("0 0 * * 7/2", 2, sloppy_ranges=True) == ["2024-01-07 00:00:00", "2024-01-14 00:00:00"]
    # With Quartz-style weekdays 7 is Saturday
    assert runs("0 0 * * 7/2", 1, sloppy_ranges=True, alternative_weekdays=True) == ["2024-01-06 00:00:00"]


def test_year_steps():
    # OCPS 1.2 section 4.4: */2 is even years, and a step past the last year is an error
    assert runs("0 0 0 1 1 * */2", 2) == ["2026-01-01 00:00:00", "2028-01-01 00:00:00"]
    assert runs("0 0 0 1 1 * */9999", 1) == ["9999-01-01 00:00:00"]
    for pattern in ("*/10000", "1-9999/10000", "2000-2100/10000"):
        with pytest.raises(CronError):
            Cron(f"0 0 0 1 1 * {pattern}")


def test_wildcard_and_step_tables():
    # Wildcards and */step fill the tables with slice assignment: same values as one by one
    pattern = CronPattern("* * * * * * *")
    assert pattern.year[0] == 0 and all(pattern.year[1:])
    assert all(pattern.second) and all(pattern.day) and all(pattern.month)
    pattern = CronPattern("*/7 */13 */5 */10 */5 * */3")
    assert [i for i, v in enumerate(pattern.second) if v] == list(range(0, 60, 7))
    assert [i for i, v in enumerate(pattern.minute) if v] == list(range(0, 60, 13))
    assert [i for i, v in enumerate(pattern.hour) if v] == list(range(0, 24, 5))
    assert [i for i, v in enumerate(pattern.day) if v] == [0, 10, 20, 30]  # days 1, 11, 21, 31
    assert [i for i, v in enumerate(pattern.month) if v] == [0, 5, 10]  # Jan, Jun, Nov
    assert [i for i, v in enumerate(pattern.year) if v] == list(range(3, 10000, 3))  # no year 0
    pattern = CronPattern("0 0 0 1 1 * 5/1000", sloppy_ranges=True)
    assert [i for i, v in enumerate(pattern.year) if v] == list(range(5, 10000, 1000))
