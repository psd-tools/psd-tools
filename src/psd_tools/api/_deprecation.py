"""Helpers for deprecating public and private attribute names."""

from __future__ import annotations

import warnings
from typing import Any


def deprecated_alias(
    owner: str, old: str, new: str, *, settable: bool = True
) -> property:
    """Return a property forwarding attribute ``old`` to ``new``, warning on each use."""
    message = f"{owner}.{old} is deprecated; use {owner}.{new}."

    def getter(self: Any) -> Any:
        warnings.warn(message, DeprecationWarning, stacklevel=2)
        return getattr(self, new)

    def setter(self: Any, value: Any) -> None:
        warnings.warn(message, DeprecationWarning, stacklevel=2)
        setattr(self, new, value)

    return property(getter, setter if settable else None)
