"""Exceptions raised by croner."""

from __future__ import annotations

from typing import Optional

__all__ = ["CronError", "CronWarning"]


class CronError(ValueError):
    """Raised for invalid patterns, options or dates.

    When the error is about one field of a pattern, :attr:`field` names it (``"second"``,
    ``"minute"``, ``"hour"``, ``"day"``, ``"month"``, ``"day_of_week"`` or ``"year"``) and
    :attr:`value` is that field as written. Both are ``None`` otherwise.
    """

    field: Optional[str] = None
    value: Optional[str] = None


class CronWarning(RuntimeWarning):
    """Warns about a scheduled job that never runs, such as one with the pattern ``0 0 31 2 *``."""
