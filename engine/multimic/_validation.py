"""Argument checks shared verbatim by the multimic stages.

Only helpers whose behavior and error text are identical in every stage live
here.  Checks whose messages differ between stages stay in their modules,
because callers and tests match those messages.
"""

from __future__ import annotations

import math
from numbers import Real
import operator
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from vad import SpeechRegion


def finite_number(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite number")
    try:
        result = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number")
    return result


def index(name: str, value: object) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        return operator.index(value)
    except TypeError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def require_integer_at_least(name: str, value: object, minimum: int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer at least {minimum}")
    try:
        result = operator.index(value)
    except TypeError as exc:
        raise ValueError(
            f"{name} must be an integer at least {minimum}"
        ) from exc
    if result < minimum:
        raise ValueError(f"{name} must be an integer at least {minimum}")
    return result


def overlap_samples(
    regions: Iterable[SpeechRegion],
    start_sample: int,
    end_sample: int,
) -> int:
    return sum(
        max(
            0,
            min(end_sample, region.end_sample)
            - max(start_sample, region.start_sample),
        )
        for region in regions
    )
