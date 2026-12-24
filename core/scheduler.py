"""Queue start/stop window scheduler supporting same-day and overnight schedules."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time

from core.models import AppSettings


def parse_hhmm(value: str, fallback: time) -> time:
    """Parse 'HH:MM' 24-hour string into a datetime.time object."""
    parts = value.strip().split(":")
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        hour = int(parts[0])
        minute = int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return time(hour=hour, minute=minute)
    return fallback


def is_within_schedule_window(now_time: time, start_hhmm: str, stop_hhmm: str) -> bool:
    """Return True if now_time falls inside [start, stop) (handles overnight wrap-around)."""
    start_t = parse_hhmm(start_hhmm, time(1, 0))
    stop_t = parse_hhmm(stop_hhmm, time(7, 0))

    if start_t == stop_t:
        return True
    if start_t < stop_t:
        return start_t <= now_time < stop_t
    # Overnight window (e.g., 23:00 -> 06:00)
    return now_time >= start_t or now_time < stop_t


class QueueScheduler:
    """Evaluates whether scheduled download execution is currently permitted."""

    def __init__(
        self,
        settings_getter: Callable[[], AppSettings],
        *,
        clock_fn: Callable[[], time] | None = None,
    ) -> None:
        self._get_settings = settings_getter
        self._clock_fn = clock_fn or (lambda: datetime.now().time())

    def is_transfer_allowed(self) -> bool:
        settings = self._get_settings()
        if not settings.schedule_enabled:
            return True
        return is_within_schedule_window(
            self._clock_fn(),
            settings.schedule_start_time,
            settings.schedule_stop_time,
        )
