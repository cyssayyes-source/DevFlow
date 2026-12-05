"""Bounded provider timing facts, never retry admission or remote stop evidence."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RetryAfter:
    status_code: int
    received_at: datetime
    delay_seconds: int
