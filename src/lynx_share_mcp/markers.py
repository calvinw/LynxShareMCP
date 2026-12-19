"""Argument checks for the Playlist marker, loop and section tools (LYNX's playlist.timeline / playlist.marker /
playlist.loop / transport.gotoMarker / transport.playSection, calvinw/LYNX-SHARE remote-api-ui builds with the
"playlistMarkers" capability; "sectionPlayback" for play_section).

Bars and beats are 1-based and whole, as the Playlist's ruler shows them; ticks are raw (960 per quarter note).
Ranges in bars are inclusive (bars 5 to 8 = four bars), in ticks half-open [start, end). LYNX converts bars with its
own ruler (time signature changes included) and checks everything again; these checks only catch mistakes early,
with the tool's own argument names.
"""

from __future__ import annotations

import math
from typing import Any

MAX_TICK = 1_000_000_000
MAX_BAR = 100_000


def _whole(name: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a whole number")
    if not math.isfinite(value) or value != int(value):
        raise ValueError(f"{name} must be a whole number (bars and beats are 1-based and whole)")
    if not low <= value <= high:
        raise ValueError(f"{name} must be from {low} to {high}")
    return int(value)


def position(bar: Any = None, beat: Any = None, tick: Any = None) -> dict[str, int]:
    """A marker position: bar (1-based) with an optional beat (1-based), or a tick; never both."""
    if (bar is None) == (tick is None):
        raise ValueError("give either bar (with an optional beat) or tick")
    if tick is not None:
        if beat is not None:
            raise ValueError("beat goes with bar, not with tick")
        return {"tick": _whole("tick", tick, 0, MAX_TICK)}
    out = {"bar": _whole("bar", bar, 1, MAX_BAR)}
    if beat is not None:
        out["beat"] = _whole("beat", beat, 1, 64)
    return out


def bar_range(start_bar: Any = None, end_bar: Any = None, start_tick: Any = None, end_tick: Any = None) -> dict[str, int]:
    """A range: inclusive bars (start_bar..end_bar) or half-open ticks [start_tick, end_tick); one kind only."""
    bars = start_bar is not None or end_bar is not None
    ticks = start_tick is not None or end_tick is not None
    if bars == ticks:
        raise ValueError("give start_bar and end_bar (inclusive), or start_tick and end_tick (end exclusive)")
    if bars:
        if start_bar is None or end_bar is None:
            raise ValueError("give both start_bar and end_bar")
        a, b = _whole("start_bar", start_bar, 1, MAX_BAR), _whole("end_bar", end_bar, 1, MAX_BAR)
        if b < a:
            raise ValueError("end_bar comes before start_bar (bars are inclusive: 5 to 8 is four bars)")
        return {"startBar": a, "endBar": b}
    if start_tick is None or end_tick is None:
        raise ValueError("give both start_tick and end_tick")
    a, b = _whole("start_tick", start_tick, 0, MAX_TICK), _whole("end_tick", end_tick, 0, MAX_TICK)
    if b <= a:
        raise ValueError("end_tick must be after start_tick (the range is [start_tick, end_tick))")
    return {"startTicks": a, "endTicks": b}


def marker_ref(marker: Any, field: str = "marker") -> Any:
    """A marker reference as LYNX takes it: a name, or {index, tick, name} copied from list_markers."""
    if isinstance(marker, str):
        if not marker.strip():
            raise ValueError(f"{field} must name a marker")
        return marker
    if isinstance(marker, dict):
        missing = [k for k in ("index", "tick", "name") if k not in marker]
        if missing:
            raise ValueError(f"{field} as an object needs index, tick and name (from list_markers); missing {missing}")
        return {"index": marker["index"], "tick": marker["tick"], "name": marker["name"]}
    raise ValueError(f"{field} must be a marker name or {{index, tick, name}} from list_markers")


def name(value: Any, field: str = "name") -> str:
    """A marker name: not blank, no control characters, no spaces at either end, at most 128 bytes."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-blank string")
    if value != value.strip():
        raise ValueError(f"{field} must not start or end with spaces")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise ValueError(f"{field} must not contain control characters")
    if len(value.encode()) > 128:
        raise ValueError(f"{field} is longer than 128 bytes")
    return value
