"""Helpers for deprecating public and private attribute names."""

from __future__ import annotations

import warnings
from typing import Any


def deprecated_alias(old: str, new: str, *, settable: bool = True) -> property:
    """Return a property forwarding attribute ``old`` to ``new``, warning on each use."""

    def warn(self: Any) -> None:
        name = type(self).__name__
        message = f"{name}.{old} is deprecated; use {name}.{new}."
        warnings.warn(message, DeprecationWarning, stacklevel=3)

    def getter(self: Any) -> Any:
        warn(self)
        return getattr(self, new)

    def setter(self: Any, value: Any) -> None:
        warn(self)
        setattr(self, new, value)

    return property(getter, setter if settable else None)
