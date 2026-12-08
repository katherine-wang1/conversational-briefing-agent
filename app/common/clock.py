"""The app's notion of "now", with an optional demo-day override.

Normally `now()` is the wall clock. With `DEMO_AT` set (an ISO time, e.g. `2026-12-03T15:20:00Z`, written
by `./scripts/dev.sh --demo` from a demo day's manifest), the app lives on that day: the date is always
the demo day's (UTC) date, and the time of day follows the wall clock, but never earlier than `DEMO_AT`
itself, so the seeded digests, notes and documents (all stamped at or before `DEMO_AT`) are always "in the
past". This lets a reader run the agent on a frozen, shipped news day (`demo/`) without re-gathering the
news, whenever they run it.

Only "what day is it / what is current" reads go through here (job deps, brief lookup, tool contexts,
memory updates). Row timestamps the database stamps itself (created_at) stay real.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache


def parse_demo_at(value: str | None) -> datetime | None:
    if not value:
        return None
    d = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)


@lru_cache
def demo_at() -> datetime | None:
    """`DEMO_AT` from settings (None when not in demo mode)."""
    from app.config.settings import get_settings

    return parse_demo_at(get_settings().demo_at)


def demo_now(anchor: datetime, real: datetime) -> datetime:
    """The wall clock's time of day moved onto the anchor's UTC date, never earlier than the anchor."""
    real = real.astimezone(UTC)
    shifted = real - (real.date() - anchor.date())
    return max(shifted, anchor)


def now() -> datetime:
    real = datetime.now(UTC)
    anchor = demo_at()
    return real if anchor is None else demo_now(anchor, real)


def in_demo() -> bool:
    return demo_at() is not None
