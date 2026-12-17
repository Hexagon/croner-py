"""Cron pattern parsing.

A faithful port of the pattern parser in croner (JavaScript) and croner-rust,
following the Open Cron Pattern Standard (OCPS) 1.0 - 1.4.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, MutableSequence, Sequence
from contextlib import contextmanager
from functools import partial
from typing import Any, Optional, Union

from ._errors import CronError

__all__ = [
    "ANY_OCCURRENCE",
    "FIXED_TIME_RULES",
    "LAST_OCCURRENCE",
    "MODES",
    "OCCURRENCE_BITMASKS",
    "CronPattern",
]

#: Bit for the last occurrence of a weekday in its month (``5#L`` / ``5L``).
LAST_OCCURRENCE = 0b100000
#: Bits for the 1st to 5th occurrence of a weekday in its month (``5#1`` ... ``5#5``).
OCCURRENCE_BITMASKS = (0b00001, 0b00010, 0b00100, 0b01000, 0b10000)
#: Every occurrence of a weekday, i.e. a plain weekday.
ANY_OCCURRENCE = 0b00001 | 0b00010 | 0b00100 | 0b01000 | 0b10000 | LAST_OCCURRENCE

#: Accepted values for the ``mode`` option.
MODES = ("auto", "5-part", "6-part", "7-part", "5-or-6-parts", "6-or-7-parts")

#: Accepted values for the ``fixed_time_rule`` option, which decides which jobs are
#: fixed-time jobs in DST handling:
#:
#: * ``"single-value"`` (default): a single value in each of second, minute and hour,
#:   such as ``30 2 * * *``.
#: * ``"no-wildcard"``: no wildcard (``*`` or ``?``) and no step in second, minute and
#:   hour, so lists and ranges such as ``30 2,14 * * *`` count too. Close to Vixie cron.
#: * ``"all"``: every job, as in croner 2.x. Same as ``FixedTimeRule::All`` in
#:   croner-rust; croner (JS) has no such value.
FIXED_TIME_RULES = ("single-value", "no-wildcard", "all")

_MODE_PARTS = {
    "5-part": (5,),
    "6-part": (6,),
    "7-part": (7,),
    "5-or-6-parts": (5, 6),
    "6-or-7-parts": (6, 7),
}

# Names are replaced in this order, so "-sun" must come before "sun": Sunday as
# the upper bound of a range is 7, so that e.g. FRI-SUN is a valid range. SUN-SUN
# is Sunday only, see _replace_alpha.
_DAY_NAMES = (
    ("-sun", "-7"),
    ("sun", "0"),
    ("mon", "1"),
    ("tue", "2"),
    ("wed", "3"),
    ("thu", "4"),
    ("fri", "5"),
    ("sat", "6"),
)

_DAY_NAMES_QUARTZ = (
    ("sun", "1"),
    ("mon", "2"),
    ("tue", "3"),
    ("wed", "4"),
    ("thu", "5"),
    ("fri", "6"),
    ("sat", "7"),
)

_MONTH_NAMES = (
    ("jan", "1"),
    ("feb", "2"),
    ("mar", "3"),
    ("apr", "4"),
    ("may", "5"),
    ("jun", "6"),
    ("jul", "7"),
    ("aug", "8"),
    ("sep", "9"),
    ("oct", "10"),
    ("nov", "11"),
    ("dec", "12"),
)

_NICKNAMES = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_DIGITS = re.compile(r"^\d+$")
_RANGE_STEP = re.compile(r"^(\d+)-(\d+)/(\d+)$")
_ILLEGAL_DOM = re.compile(r"[^/*0-9,\-WwLl]")
_ILLEGAL_DOW = re.compile(r"[^/*0-9,\-#Ll]")
_ILLEGAL = re.compile(r"[^/*0-9,\-]")
# A month or day name has to stand alone: no letter, digit, slash or hash before it, and
# nothing but L (FRIL), a hyphen, a comma, a slash or a hash after it.
_NAME_BEFORE = re.compile(r"[a-z\d/#]", re.IGNORECASE)
_NAME_AFTER = re.compile(r"[a-km-z\d]", re.IGNORECASE)
_ENDS_WITH_SUN = re.compile(r"(^|[^a-z\d])sun$", re.IGNORECASE)

_Nth = Union[int, str, None]

#: The fields in pattern order, after a missing second and year are filled in.
FIELDS = ("second", "minute", "hour", "day", "month", "day_of_week", "year")




def _int(value: str, what: str, conf: str) -> int:
    if not _DIGITS.match(value):
        raise CronError(f"{what} is not a number: '{conf}'")
    return int(value)


class CronPattern:
    """A parsed cron pattern.

    Field values are kept as lookup tables in the same layout as croner (JavaScript):

    * ``second``, ``minute`` - 60 entries, index = value
    * ``hour`` - 24 entries, index = value
    * ``day`` - 31 entries, index = day of month - 1
    * ``month`` - 12 entries, index = month - 1
    * ``day_of_week`` - 7 entries, index 0 = Sunday, values are occurrence bitmasks
    * ``year`` - 10000 entries, index = year (1 - 9999)

    :param pattern: The cron pattern, e.g. ``"*/5 * * * *"``.
    :param mode: Field count mode, one of :data:`MODES`.
    :param alternative_weekdays: Quartz-style weekday numbering (1 = Sunday ... 7 = Saturday).
    :param sloppy_ranges: Accept non-standard steps like ``/10`` or ``5/10``.
    :param fixed_time_rule: Which jobs are fixed-time jobs in DST handling, one of
        :data:`FIXED_TIME_RULES`.
    :raises CronError: If the pattern is invalid.
    """

    def __init__(
        self,
        pattern: str,
        *,
        mode: str = "auto",
        alternative_weekdays: bool = False,
        sloppy_ranges: bool = False,
        fixed_time_rule: str = "single-value",
    ) -> None:
        if not isinstance(pattern, str):
            raise CronError("pattern must be a str")
        if mode not in MODES:
            raise CronError(
                "mode must be one of " + ", ".join(repr(m) for m in MODES) + "."
            )
        if fixed_time_rule not in FIXED_TIME_RULES:
            raise CronError(
                "fixed_time_rule must be one of "
                + ", ".join(repr(r) for r in FIXED_TIME_RULES)
                + "."
            )

        self.pattern: str = pattern
        self.mode: str = mode
        self.alternative_weekdays: bool = alternative_weekdays
        self.sloppy_ranges: bool = sloppy_ranges
        self.fixed_time_rule: str = fixed_time_rule

        self.second: list[int] = [0] * 60
        self.minute: list[int] = [0] * 60
        self.hour: list[int] = [0] * 24
        self.day: list[int] = [0] * 31
        self.month: list[int] = [0] * 12
        self.day_of_week: list[int] = [0] * 7
        self.year: bytearray = bytearray(10000)
        self.nearest_weekdays: list[int] = [0] * 31

        self.last_day_of_month: bool = False
        self.last_weekday: bool = False
        self.star_dom: bool = False
        self.star_dow: bool = False
        self.star_year: bool = False
        #: OCPS 1.4 ``+`` prefix in the day-of-week field: combine DOM and DOW with AND.
        self.use_and_logic: bool = False
        #: Fixed-time and interval jobs handle DST transitions differently. By default a
        #: fixed-time job has a single, non-wildcard, non-stepped value in each of second,
        #: minute and hour, see :data:`FIXED_TIME_RULES`.
        self.is_fixed_time: bool = False

        # Step and wildcard information, used by describe()
        self.steps: dict[str, int] = dict.fromkeys(
            ("second", "minute", "hour", "day", "month", "day_of_week", "year"), 1
        )
        self.wildcards: dict[str, bool] = {k: False for k in self.steps}

        self._parse()

    # ------------------------------------------------------------------ parsing

    def _parse(self) -> None:
        source = self.pattern
        if "@" in source:
            source = self._handle_nicknames(source).strip()

        parts = source.split() or [""]
        count = len(parts)

        if count < 5 or count > 7:
            raise CronError(
                f"invalid configuration format ('{source}'), exactly five, six, "
                "or seven space separated parts are required."
            )

        if self.mode != "auto":
            expected = _MODE_PARTS[self.mode]
            if count not in expected:
                expected_str = " or ".join(str(e) for e in expected)
                raise CronError(
                    f"mode '{self.mode}' requires exactly {expected_str} parts, "
                    f"but pattern '{source}' has {count} parts."
                )

        if len(parts) == 5:
            parts.insert(0, "0")
        if len(parts) == 6:
            parts.append("*")

        # The fields as written, so that an error about one field can name it and show its value
        written = parts.copy()

        @contextmanager
        def in_field(index: int) -> Iterator[None]:
            try:
                yield
            except CronError as e:
                if e.field is None:
                    e.field = FIELDS[index]
                    e.value = written[index]
                raise

        # OCPS 1.4: '?' is an alias for '*'
        parts = [p.replace("?", "*") for p in parts]

        # A day field is unrestricted when its first list item is a wildcard, so "*,15" counts
        # as "*" when combining day-of-month and day-of-week (OCPS 1.0 section 6.1). Read it
        # before L and LW are taken out of the list, so that "L,*" stays restricted.
        self.star_dom = parts[3].split(",")[0] == "*"

        # L and LW in day-of-month are values of their own: "L", "LW", "15,L" or "L,LW"
        if "L" in parts[3].upper():
            items = parts[3].split(",")
            if any(item == "" or (item.upper() not in ("L", "LW") and "L" in item.upper()) for item in items):
                with in_field(3):
                    raise CronError(
                        f"Syntax error, L and LW have to be values of their own in day-of-month ('{parts[3]}')."
                    )
            self.last_day_of_month = any(item.upper() == "L" for item in items)
            self.last_weekday = any(item.upper() == "LW" for item in items)
            parts[3] = ",".join(item for item in items if item.upper() not in ("L", "LW"))

        if parts[6] == "*":
            self.star_year = True

        if len(parts[4]) >= 3:
            with in_field(4):
                parts[4] = self._replace_alpha(parts[4], _MONTH_NAMES)
        if len(parts[5]) >= 3:
            with in_field(5):
                parts[5] = self._replace_alpha(
                    parts[5], _DAY_NAMES_QUARTZ if self.alternative_weekdays else _DAY_NAMES
                )

        # OCPS 1.4: '+' prefix in day-of-week for explicit AND logic
        if parts[5].startswith("+"):
            self.use_and_logic = True
            parts[5] = parts[5][1:]
            if parts[5] == "":
                with in_field(5):
                    raise CronError("Day-of-week field cannot be empty after '+' modifier.")

        # The first list item decides, as for day-of-month
        self.star_dow = parts[5].split(",")[0] == "*"

        if self.mode == "5-part":
            parts[0] = "0"
            parts[6] = "*"
        elif self.mode in ("6-part", "5-or-6-parts"):
            parts[6] = "*"
        if parts[6] == "*":
            self.star_year = True

        offsets = (0, 0, 0, -1, -1, -1 if self.alternative_weekdays else 0, 0)
        for index, part in enumerate(parts):
            with in_field(index):
                self._throw_at_illegal_characters(index, part)
        for index, (kind, part) in enumerate(zip(FIELDS, parts)):
            with in_field(index):
                self._part_to_array(
                    kind, part, offsets[index], ANY_OCCURRENCE if kind == "day_of_week" else 1
                )

        single_value = self.fixed_time_rule == "single-value"

        def is_fixed(part: str, values: list[int]) -> bool:
            return (
                "*" not in part
                and "/" not in part
                and (not single_value or sum(1 for v in values if v) == 1)
            )

        self.is_fixed_time = self.fixed_time_rule == "all" or (
            is_fixed(parts[0], self.second)
            and is_fixed(parts[1], self.minute)
            and is_fixed(parts[2], self.hour)
        )

    def _table(self, kind: str) -> MutableSequence[int]:
        table: MutableSequence[int] = getattr(self, kind)
        return table

    def _size(self, kind: str) -> int:
        return len(self._table(kind))

    def _part_to_array(self, kind: str, conf: str, offset: int, default: int) -> None:
        if conf == "" and not (kind == "day" and (self.last_day_of_month or self.last_weekday)):
            raise CronError(
                f"configuration entry {kind} ({conf}) is empty, check for trailing spaces."
            )

        if conf == "*":
            self.wildcards[kind] = True
            table = self._table(kind)
            start = 1 if kind == "year" else 0
            # Slice assignment: the year table has 10000 entries, a Python loop made parsing slow
            table[start:] = [default] * (len(table) - start)
            return

        split = conf.split(",")
        if len(split) > 1:
            for part in split:
                self._part_to_array(kind, part, offset, default)
        elif "-" in conf and "/" in conf:
            self._handle_range_with_stepping(conf, kind, offset, default)
        elif "-" in conf:
            self._handle_range(conf, kind, offset, default)
        elif "/" in conf:
            self._handle_stepping(conf, kind, offset, default)
        elif conf != "":
            self._handle_number(conf, kind, offset, default)

    @staticmethod
    def _throw_at_illegal_characters(i: int, part: str) -> None:
        regex = _ILLEGAL_DOM if i == 3 else _ILLEGAL_DOW if i == 5 else _ILLEGAL
        if regex.search(part):
            raise CronError(f"configuration entry {i} ({part}) contains illegal characters.")

    def _extract_nth(self, conf: str, kind: str) -> tuple[str, _Nth]:
        rest = conf
        nth: _Nth = None
        if "#" in rest:
            if kind != "day_of_week":
                raise CronError("nth (#) only allowed in day-of-week field")
            pieces = rest.split("#")
            if len(pieces) != 2 or pieces[1] == "":
                raise CronError(f"Syntax error, illegal nth weekday: '{conf}'")
            rest, nth = pieces
        elif rest.upper().endswith("L"):
            if kind != "day_of_week":
                raise CronError(
                    "L modifier only allowed in day-of-week field "
                    "(use L alone for day-of-month)"
                )
            nth = "L"
            rest = rest[:-1]
        return rest, nth

    def _handle_number(self, conf: str, kind: str, offset: int, default: int) -> None:
        rest, nth = self._extract_nth(conf, kind)
        if "W" in conf.upper():
            if kind != "day":
                raise CronError(
                    "Nearest weekday modifier (W) only allowed in day-of-month."
                )
            if not rest.upper().endswith("W"):
                raise CronError(f"Invalid nearest weekday value: '{conf}'")
            kind = "nearest_weekdays"
            rest = rest[:-1]
        index = _int(rest, "day" if kind == "nearest_weekdays" else kind, conf) + offset
        self._set_part(kind, index, nth if nth is not None else default)

    def _written(self, kind: str, index: int) -> str:
        """Field name and value of an index as written in the pattern, for an error message.

        Day of month and month count from 1 in a pattern, and so do weekdays with
        Quartz-style weekdays.
        """
        if kind in ("day", "month"):
            return f"{kind}: {index + 1}"
        if kind == "nearest_weekdays":
            return f"day: {index + 1}W"
        if kind == "day_of_week" and self.alternative_weekdays:
            return f"{kind}: {index + 1}"
        return f"{kind}: {index}"

    def _check_index(self, kind: str, index: int) -> int:
        """Raise if ``index`` is out of range for ``kind``, and return it normalized
        (day-of-week 7 is Sunday, 0, unless with Quartz-style weekdays)."""
        if kind == "day_of_week":
            # Sunday is both 0 and 7. Not with Quartz-style weekdays, where 7 is Saturday
            # and index 7 comes from an 8.
            if index == 7 and not self.alternative_weekdays:
                index = 0
            if index < 0 or index > 6:
                raise self._out_of_range(kind, index)
            return index

        if kind in ("second", "minute"):
            valid = 0 <= index < 60
        elif kind == "hour":
            valid = 0 <= index < 24
        elif kind in ("day", "nearest_weekdays"):
            valid = 0 <= index < 31
        elif kind == "month":
            valid = 0 <= index < 12
        elif kind == "year":
            valid = 1 <= index < 10000
        else:  # pragma: no cover - internal
            raise CronError(f"Invalid part specified: {kind}")
        if not valid:
            raise self._out_of_range(kind, index)
        return index

    def _out_of_range(self, kind: str, index: int) -> CronError:
        if kind == "day_of_week":
            supported = "1-7" if self.alternative_weekdays else "0-7"
        else:
            supported = {
                "second": "0-59",
                "minute": "0-59",
                "hour": "0-23",
                "day": "1-31",
                "nearest_weekdays": "1-31",
                "month": "1-12",
                "year": "1-9999",
            }[kind]
        return CronError(
            f"Invalid value for {self._written(kind, index)} (supported range: {supported})"
        )

    def _set_part(self, kind: str, index: int, value: _Nth) -> None:
        index = self._check_index(kind, index)
        if kind == "day_of_week":
            self._set_nth_weekday_of_month(index, value)
            return
        if not isinstance(value, int):  # pragma: no cover - only day_of_week takes # and L
            raise CronError(f"Invalid value for {kind}: {value}")
        self._table(kind)[index] = value

    def _validate_range(self, lower: int, upper: int, steps: Optional[int], kind: str, conf: str) -> None:
        if lower > upper:
            raise CronError(f"From value is larger than to value: '{conf}'")
        if steps is not None:
            if steps == 0:
                raise CronError("Syntax error, illegal stepping: 0")
            # Year 0 does not exist, so a year step can be at most the last year (9999)
            max_steps = self._size(kind) - 1 if kind == "year" else self._size(kind)
            if steps > max_steps:
                raise CronError(
                    f"Syntax error, steps cannot be greater than maximum value of part ({max_steps})"
                )

    def _handle_range_with_stepping(self, conf: str, kind: str, offset: int, default: int) -> None:
        if "W" in conf.upper():
            raise CronError("Syntax error, W is not allowed in ranges with stepping.")
        rest, nth = self._extract_nth(conf, kind)
        m = _RANGE_STEP.match(rest)
        if m is None:
            raise CronError(f"Syntax error, illegal range with stepping: '{conf}'")
        lower = int(m.group(1)) + offset
        upper = int(m.group(2)) + offset
        steps = int(m.group(3))
        if self._wraps(kind, lower, upper):
            self._validate_range(0, 6, steps, kind, conf)
            self.steps[kind] = steps
            self._set_wrapped_range(lower, upper, steps, nth if nth is not None else default)
            return
        self._validate_range(lower, upper, steps, kind, conf)
        # Check both bounds, since the steps can skip past an upper bound out of range
        self._check_index(kind, lower)
        self._check_index(kind, upper)
        self.steps[kind] = steps
        for i in range(lower, upper + 1, steps):
            self._set_part(kind, i, nth if nth is not None else default)

    def _wraps(self, kind: str, lower: int, upper: int) -> bool:
        """With Quartz-style weekdays, a day-of-week range whose end is before its start
        wraps around the week, as in Quartz and croner-rust: ``SAT-SUN`` (``7-1``) is
        Saturday and Sunday, ``FRI-MON`` is Friday to Monday."""
        return (
            kind == "day_of_week"
            and self.alternative_weekdays
            and lower > upper
            and lower <= 6
            and upper >= 0
        )

    def _set_wrapped_range(self, lower: int, upper: int, steps: int, value: _Nth) -> None:
        for i in range(lower, upper + 7 + 1, steps):
            self._set_part("day_of_week", i - 7 if i > 6 else i, value)

    def _handle_range(self, conf: str, kind: str, offset: int, default: int) -> None:
        if "W" in conf.upper():
            raise CronError("Syntax error, W is not allowed in a range.")
        rest, nth = self._extract_nth(conf, kind)
        split = rest.split("-")
        if len(split) != 2:
            raise CronError(f"Syntax error, illegal range: '{conf}'")
        lower = _int(split[0], "lower range", conf) + offset
        upper = _int(split[1], "upper range", conf) + offset
        if self._wraps(kind, lower, upper):
            self._set_wrapped_range(lower, upper, 1, nth if nth is not None else default)
            return
        self._validate_range(lower, upper, None, kind, conf)
        for i in range(lower, upper + 1):
            self._set_part(kind, i, nth if nth is not None else default)

    def _handle_stepping(self, conf: str, kind: str, offset: int, default: int) -> None:
        if "W" in conf.upper():
            raise CronError("Syntax error, W is not allowed in parts with stepping.")
        rest, nth = self._extract_nth(conf, kind)
        split = rest.split("/")
        if len(split) != 2:
            raise CronError(f"Syntax error, illegal stepping: '{conf}'")

        if not self.sloppy_ranges:
            if split[0] == "":
                raise CronError(
                    f"Syntax error, stepping with missing prefix ('{conf}') is not "
                    "allowed. Use wildcard (*/step) or range (min-max/step) instead."
                )
            if split[0] != "*":
                raise CronError(
                    f"Syntax error, stepping with numeric prefix ('{conf}') is not "
                    "allowed. Use wildcard (*/step) or range (min-max/step) instead."
                )
        elif split[0] == "":
            split[0] = "*"

        start = 0
        if split[0] != "*":
            start = _int(split[0], "start", conf) + offset
        else:
            self.wildcards[kind] = True

        steps = _int(split[1], "stepping", conf)
        self._validate_range(0, self._size(kind) - 1, steps, kind, conf)
        self.steps[kind] = steps

        if split[0] != "*":
            # A start outside the field is an error, as any out-of-range value (OCPS 1.0)
            if kind == "day_of_week" and start == 7 and not self.alternative_weekdays:
                # 7/n is 7-7/n, Sunday only, as in croner-rust and croner-dotnet
                self._set_part(kind, 0, nth if nth is not None else default)
                return
            self._check_index(kind, start)

        if kind != "day_of_week":
            # All indexes are in range here, so set them in one slice assignment (fast for years)
            table = self._table(kind)
            table[start::steps] = [default] * len(range(start, len(table), steps))
            if kind == "year":
                table[0] = 0  # There is no year 0
            return
        for i in range(start, self._size(kind), steps):
            self._set_part(kind, i, nth if nth is not None else default)

    @staticmethod
    def _replace_alpha(conf: str, mapping: Sequence[tuple[str, str]]) -> str:
        """Replace month or day names with their numbers.

        A name has to stand alone, or ``SUN6`` would be read as 6 and ``JANFEB`` as 12.
        ``SUN-SUN`` is Sunday only, not ``0-7``.
        """

        def replace(match: re.Match[str], value: str) -> str:
            whole = match.string
            # A name has three letters, a match of "-sun" also has the hyphen in front of them
            start = match.end() - 3
            before = whole[start - 1 : start] if start > 0 else ""
            after = whole[start + 3 : start + 4]
            if (before and _NAME_BEFORE.match(before)) or (after and _NAME_AFTER.match(after)):
                raise CronError(f"Syntax error, a month or day name has to stand alone ('{conf}').")
            if match.group().startswith("-") and _ENDS_WITH_SUN.search(whole[: match.start()]):
                return "-0"
            return value

        for name, value in mapping:
            conf = re.sub(re.escape(name), partial(replace, value=value), conf, flags=re.IGNORECASE)
        return conf

    def _handle_nicknames(self, pattern: str) -> str:
        clean = pattern.strip().lower()
        if clean == "@weekly" and self.alternative_weekdays:
            return "0 0 * * 1"  # Sunday is 1 with Quartz-style weekdays
        if clean == "@reboot":
            raise CronError(
                "@reboot is not supported, it needs system startup detection"
            )
        return _NICKNAMES.get(clean, pattern)

    def _set_nth_weekday_of_month(self, index: int, nth: _Nth) -> None:
        dow = self.day_of_week
        if isinstance(nth, str):
            if nth.upper() == "L":
                dow[index] |= LAST_OCCURRENCE
                return
            if _DIGITS.match(nth):
                nth = int(nth)
            else:
                raise CronError(
                    f"nth weekday out of range, should be 1-5 or L. Value: {nth}"
                )
        if nth == ANY_OCCURRENCE:
            dow[index] = ANY_OCCURRENCE
        elif nth is not None and 0 < nth < 6:
            dow[index] |= OCCURRENCE_BITMASKS[nth - 1]
        else:
            raise CronError(
                f"nth weekday out of range, should be 1-5 or L. Value: {nth}"
            )

    # ----------------------------------------------------------------- helpers

    def values(self, kind: str) -> list[int]:
        """Return the plain values set in a field, in the units used in patterns.

        ``kind`` is one of ``second``, ``minute``, ``hour``, ``day``, ``month``,
        ``day_of_week`` (0 = Sunday) or ``year``. Values selected only through
        ``L``, ``W`` or ``#`` are not included.
        """
        table = self._table(kind)
        base = 1 if kind in ("day", "month") else 0
        if kind == "day_of_week":
            return [i for i, v in enumerate(table) if v == ANY_OCCURRENCE]
        return [i + base for i, v in enumerate(table) if v]

    def _key(self) -> tuple[Any, ...]:
        return (
            tuple(self.second),
            tuple(self.minute),
            tuple(self.hour),
            tuple(self.day),
            tuple(self.month),
            tuple(self.day_of_week),
            bytes(self.year),
            tuple(self.nearest_weekdays),
            self.last_day_of_month,
            self.last_weekday,
            self.star_dom,
            self.star_dow,
            self.star_year,
            self.use_and_logic,
            self.is_fixed_time,
        )

    def __eq__(self, other: object) -> bool:
        """Patterns are equal when they match the same times, with the same DST handling.

        ``CronPattern("@daily") == CronPattern("0 0 * * *")`` is true.
        """
        if not isinstance(other, CronPattern):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __str__(self) -> str:
        return self.pattern

    def __repr__(self) -> str:
        return f"CronPattern({self.pattern!r})"
