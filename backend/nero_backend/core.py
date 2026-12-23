"""Shared application lifecycle state, not a global singleton."""

from dataclasses import dataclass


@dataclass
class LifecycleState:
    initialized: bool = False
