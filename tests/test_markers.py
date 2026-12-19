"""markers.py: the Playlist marker / loop tools' argument checks (no LYNX needed)."""

import math

import pytest

from lynx_share_mcp import markers


def test_position_bar_beat_or_tick():
    assert markers.position(bar=13) == {"bar": 13}
    assert markers.position(bar=5, beat=3) == {"bar": 5, "beat": 3}
    assert markers.position(tick=46080) == {"tick": 46080}
    assert markers.position(bar=5.0) == {"bar": 5}  # (a whole float is fine)
    for bad in ({}, {"bar": 5, "tick": 0}, {"tick": 0, "beat": 1}, {"bar": 0}, {"bar": 1.5}, {"bar": True},
                {"bar": math.nan}, {"bar": math.inf}, {"tick": -1}, {"bar": "5"}, {"bar": 5, "beat": 0}):
        with pytest.raises(ValueError):
            markers.position(**bad)


def test_bar_range_inclusive_bars_or_half_open_ticks():
    assert markers.bar_range(5, 8) == {"startBar": 5, "endBar": 8}
    assert markers.bar_range(5, 5) == {"startBar": 5, "endBar": 5}  # (one bar)
    assert markers.bar_range(start_tick=15360, end_tick=30720) == {"startTicks": 15360, "endTicks": 30720}
    for bad in ({}, {"start_bar": 8, "end_bar": 5}, {"start_bar": 5}, {"start_bar": 5, "end_bar": 8, "start_tick": 0},
                {"start_tick": 10, "end_tick": 10}, {"start_tick": 20, "end_tick": 10}, {"start_bar": 0, "end_bar": 2},
                {"start_bar": 1.5, "end_bar": 2}, {"start_tick": 0}):
        with pytest.raises(ValueError):
            markers.bar_range(**bad)


def test_marker_references_and_names():
    assert markers.marker_ref("Verse") == "Verse"
    ref = {"index": 2, "tick": 30720, "name": "Hook", "kind": "marker", "bar": 9}
    assert markers.marker_ref(ref) == {"index": 2, "tick": 30720, "name": "Hook"}  # (only the identity goes to LYNX)
    for bad in ("", "  ", {"index": 2}, 3, None):
        with pytest.raises(ValueError):
            markers.marker_ref(bad)
    assert markers.name("Pré-refrão") == "Pré-refrão"
    for bad in ("", " ", " Verse", "Verse ", "a\tb", "a\x7f", "x" * 129, 5):
        with pytest.raises(ValueError):
            markers.name(bad)
