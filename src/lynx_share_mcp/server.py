"""lynx-share-mcp: an MCP server that drives LYNX SHARE through its official Remote Control API (lynx-control/1).

Run with:
    python -m lynx_share_mcp        # stdio, started by an MCP client such as Claude Code or Codex
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from . import library, listening, markers, serum_preset, theory
from .remote import LynxError, RemoteClient

logging.basicConfig(level=os.environ.get("LYNX_MCP_LOG_LEVEL", "INFO").upper(), stream=sys.stderr,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("lynx_share_mcp")

client = RemoteClient()

# Used when LYNX_BIN is unset: a LYNX-SHARE clone next to this repo, built with CMake into build/. JUCE's build output
# is an app bundle on macOS and a plain executable on Linux.
_BUILD = Path(__file__).resolve().parents[3] / "LYNX-SHARE" / "build" / "LYNX_artefacts" / "Release"
DEFAULT_BIN = str(_BUILD / "LYNX.app/Contents/MacOS/LYNX" if sys.platform == "darwin" else _BUILD / "LYNX")

Unit = Literal["beats", "ticks"]
Ref = str | int  # an id from get_project_state, a name, or a 0-based index

# Every note field pattern.replace_notes requires, with LYNX's defaults (core/Song.h's Note).
NOTE_DEFAULTS: dict[str, Any] = {
    "start": 0, "length": 240, "channel": 0, "key": 60, "velocity": 0.78, "pan": 0.0, "muted": False,
    "finePitch": 0.0, "slide": False, "porta": False, "release": 0.5, "modX": 0.5, "modY": 0.5, "colour": 0,
    "group": 0, "chance": 1.0, "velocityRange": 0.0, "chanceGroup": 0, "chanceOne": False,
}
# LYNX SHARE 0.1.30+ requires each note's MPE curves; 0.1.29 rejects the field. Added only when the app wants it.
NO_EXPRESSION: dict[str, Any] = {"pitch": [], "timbre": [], "pressure": []}
CONTINUOUS = 2**31 - 1  # numSteps of a continuous parameter

INSTRUCTIONS = """\
Controls LYNX SHARE, an open-source FL Studio-style DAW, through its official Remote Control API.

How the project works:
- get_project_state gives a summary by default: channels, patterns, the song's form (which parts sound in which bars)
  and each playlist track's clips as bar runs (bars are 1-based). detail="full" gives ids, every clip with its clipId
  and raw ticks. Refer to a channel or pattern by its exact name or its 0-based index (or an id from detail="full").
  Indices shift when things are deleted. Mixer tracks are indices (0 = master), playlist tracks are 0-based indices.
- Positions and lengths are in beats (quarter notes) by default; pass unit="ticks" for raw ticks (ppq = 960 per
  beat). get_project_state detail="full" reports ticks.
- Note keys are MIDI numbers (60 = middle C); a note may instead give "note": "C4", "Bb2", "F#3". get_notes shows
  both and leaves out fields at their default. Velocity 0..1 (default 0.78), note pan -1..1 (0 = centre).
- To hear notes a channel needs an instrument from list_instruments: built-in ones (Synth, Kick, Snare, Hat, Clap,
  3x Osc, ...) or plugins such as "Serum 2".
- Plugin sounds (e.g. Serum 2) are shaped with plugin_params (search parameters by name) and set_plugin_params.
  Values are normalized 0..1; plugin_params shows what each value means (displayValue, e.g. "425 Hz"). Serum 2's
  Macro 1-8 are usually the most musical controls. A switch or menu parameter (steps > 1) snaps to its steps.
- Effects live on mixer tracks: list_effects, add_effect(mixer_track, effect), get_effects; their parameters with
  plugin_params / set_plugin_params(mixer_track=..., slot=...). A channel's mixer track is its "mixer".
- Mixer routing (remote-api-ui builds with mixer.route): get_mixer shows names, routes and sends; route_mixer adds a
  send / bus / sidechain between mixer tracks; set_mixer_track(name=...) renames one. Playlist tracks linked to a
  mixer track share its name, so renaming one can rename the other.
- For a variation, clone_pattern copies a pattern with its notes; replace_instrument tries another sound on a part.
- A good layout is one channel per pattern (e.g. a "Bass" pattern holding only the bass channel's notes), so the
  sections of a song are built by placing patterns in the playlist (place_pattern), stacked on different tracks.
- Every edit tool is one undo step; the user can undo it with Cmd+Z (Ctrl+Z on Linux).

Limits of this API:
- A stock LYNX SHARE refuses edits while playing: call stop first. calvinw/LYNX-SHARE remote-api-ui builds whose
  status capabilities include editsWhilePlaying take every edit while the music plays (no need to stop): notes,
  patterns, clips, channels, effects, undo; plugin knobs (set_plugin_params) turn live there and are not undo steps.
  Only restoring a running plugin's saved preset in place still waits for stop. Older fork builds: only
  write_notes / clear_notes (notesWhilePlaying), set_track (tracksWhilePlaying) and set_channel / set_mixer_track
  levels (levelsWhilePlaying).
- Playlist tracks have an on/off switch (get_project_state "tracks"[i].muted); set_track switches it (and solos).
  To audition alternatives stacked on tracks, switch tracks rather than muting clips.
- An edit is refused when the project changed since it was read (code "changed"): read again and redo the plan.
- An "uncertain" error means the edit may have happened: read the project before doing anything else.
- A stock LYNX SHARE release cannot save, pause, play from a position, select a channel or open the piano roll
  through this API (those tools then say so; ask the user). Builds of calvinw/LYNX-SHARE's remote-api-ui branch can.
- selected_sound tells what the user highlighted in LYNX's Browser; load_sound(sound="selected") loads it ("use
  this one as the kick"). Needs browser.selection (remote-api-ui builds).
- To put a sample on the playlist as an audio clip (its waveform, as a Browser drag does), use place_sample
  (sound="selected" for the Browser's highlighted file); load_sound instead makes a Sampler channel played by notes.
- The piano roll shows ONE channel in the CURRENT pattern. After writing notes the user should look at, call
  select(pattern=..., channel=..., piano_roll=True).
- Do not save after every edit: save_project only when the user asks.
- listen captures what the Master plays to a local WAV while it keeps playing (remote-api-ui builds with the
  "listen" capability): listen() = the next whole pass of the playing loop, listen(loops=2), listen(seconds=10),
  listen(last_seconds=15) from the Audio logger. The result is a file path, not audio you have heard: pass the WAV to an
  audio-capable input to listen, and say whether you heard it or only read its numbers.
- Playlist markers and sections (remote-api-ui builds with "playlistMarkers"): list_markers shows the markers, the
  sections they make (a section runs from a plain named marker to the next one, the last to the song's end), the stored
  loop and what playback really loops. "Loop the verse" = loop_section("Verse"); "loop bars 5 to 8" = set_loop(5, 8)
  (bars are 1-based and inclusive); "clear the loop" = clear_loop(); "go to the hook" = go_to_marker("Hook");
  add_marker / rename_marker / delete_marker change plain markers only (one undo step each). Loop changes keep playback
  playing or stopped unless start_playback=True. play_section("Hook") plays it once and stops at its end
  ("sectionPlayback"). listen() always captures the next whole pass of whatever loops; it never picks a section, so
  loop the section first, then listen.

Writing music:
- analyze_pattern gives a pattern's chords, the song's key and Roman numerals; use it to learn the harmony before
  writing a part over it.
- Chords with no bass under them need the root as the lowest note, or the harmony is misheard.
- After writing a bass line, run check_bass against the chord pattern: every long note should be a chord tone
  (root, third or fifth); short notes outside the chord are fine as passing notes.

If a call says Remote Control is not on, call lynx_launch (or ask the user to turn on Settings > General >
Remote control).
"""


# ---- helpers ----------------------------------------------------------------------------------------------------
def _to_ticks(v: float | None, unit: Unit, ppq: int) -> int | None:
    if v is None:
        return None
    return int(round(v * ppq)) if unit == "beats" else int(round(v))


def _from_ticks(t: float | None, unit: Unit, ppq: int) -> float | None:
    if t is None:
        return None
    return round(t / ppq, 6) if unit == "beats" else t


def _binary() -> str:
    return str(Path(os.environ.get("LYNX_BIN", DEFAULT_BIN)).expanduser())


_ops: dict[str, set[str]] = {}


def _operations() -> set[str]:
    """api.describe's operations, per running app (its controlEpoch)."""
    d = client.call("api.describe")
    key = d["controlEpoch"]
    if key not in _ops:
        _ops.clear()
        _ops[key] = set(d["operations"])
    return _ops[key]


def _session() -> dict[str, Any]:
    return client.call("session.inspect")


def _find(rows: list[dict], ref: Ref, id_key: str, what: str) -> dict:
    """The row of `rows` that `ref` names: an id, an exact (then case-insensitive) name, or an index."""
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit() and len(ref) < 6):
        i = int(ref)
        if 0 <= i < len(rows):
            return rows[i]
        raise LynxError(f"no {what} at index {i} (there are {len(rows)})", "invalid")
    for match in (lambda r: r.get(id_key) == ref, lambda r: r.get("name") == ref,
                  lambda r: str(r.get("name", "")).lower() == str(ref).lower()):
        found = [r for r in rows if match(r)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise LynxError(f"{len(found)} {what}s are named {ref!r}; use an id", "invalid")
    names = ", ".join(repr(r.get("name")) for r in rows[:40])
    raise LynxError(f"no {what} {ref!r}; there are: {names}", "invalid")


def _channel(s: dict, ref: Ref) -> dict:
    return _find(s["channels"], ref, "channelId", "channel")


def _pattern(s: dict, ref: Ref) -> dict:
    return _find(s["patterns"], ref, "patternId", "pattern")


def _all_notes(index: int) -> list[dict]:
    notes: list[dict] = []
    offset = 0
    while True:
        page = client.call("pattern.notes", {"index": index, "offset": offset, "limit": 256})
        notes += page["notes"]
        if "nextOffset" not in page:
            return notes
        offset = page["nextOffset"]


def _instrument(name: str) -> dict:
    """The catalog entry named `name` (exact, then case-insensitive; a VST3 is preferred over an AU since it reports
    its parameters' steps)."""
    cat = client.call("instrument.catalog", {"query": name, "limit": 256})["instruments"]
    for match in (lambda i: i["name"] == name, lambda i: i["name"].lower() == name.lower()):
        found = [i for i in cat if match(i) and i.get("available", True)]
        if found:
            order = {"VST3": 0, "CLAP": 1, "AudioUnit": 2}
            return sorted(found, key=lambda i: order.get(i.get("format", ""), 3))[0]
    if cat:
        raise LynxError(f"unknown instrument {name!r}; did you mean one of: "
                        + ", ".join(sorted({i['name'] for i in cat})[:20]), "invalid")
    raise LynxError(f"unknown instrument {name!r}; see list_instruments", "invalid")


def _plugin_target(s: dict, channel: Ref | None, mixer_track: int | None = None, slot: int | None = None) -> dict:
    """A channel's plugin instrument, or the effect in `slot` of mixer track `mixer_track`."""
    if mixer_track is not None or slot is not None:
        if channel is not None or mixer_track is None or slot is None:
            raise LynxError("give either channel, or mixer_track and slot (an effect; see get_effects)", "invalid")
        return {"kind": "effect", "mixerIndex": mixer_track, "effectIndex": slot}
    if channel is None:
        raise LynxError("give channel (its plugin instrument), or mixer_track and slot (an effect)", "invalid")
    ch = _channel(s, channel)
    return {"kind": "instrument", "channelIndex": ch["index"]}


def _effect(name: str) -> dict:
    """The effect.catalog entry named `name` (exact, then case-insensitive; LYNX's own effects first, then VST3)."""
    cat, offset = [], 0
    while True:
        page = client.call("effect.catalog", {"query": name, "offset": offset, "limit": 512})
        cat += page["effects"]
        if "nextOffset" not in page:
            break
        offset = page["nextOffset"]
    for match in (lambda e: e["name"] == name, lambda e: e["name"].lower() == name.lower()):
        found = [e for e in cat if match(e)]
        if found:
            order = {"native": 0, "VST3": 1, "CLAP": 2, "AudioUnit": 3}
            return sorted(found, key=lambda e: order.get(e.get("format") or e["type"], 4))[0]
    if cat:
        raise LynxError(f"unknown effect {name!r}; did you mean one of: "
                        + ", ".join(sorted({e['name'] for e in cat})[:20]), "invalid")
    raise LynxError(f"unknown effect {name!r}; see list_effects", "invalid")


def _all_params(target: dict) -> tuple[dict, list[dict]]:
    first = client.call("plugin.inspect", {"target": target, "offset": 0, "limit": 256})
    params = list(first["parameters"])
    offset = first.get("nextOffset")
    while offset is not None:
        page = client.call("plugin.inspect", {"target": target, "offset": offset, "limit": 256})
        params += page["parameters"]
        offset = page.get("nextOffset")
    return first, params


def _param_row(p: dict) -> dict:
    row = {"index": p["index"], "name": p["name"], "value": round(p["value"], 5),
           "display": (p.get("displayValue") or "").strip() + (f" {p['label']}" if p.get("label") else "")}
    steps = p.get("numSteps", CONTINUOUS)
    if 1 < steps < CONTINUOUS:
        row["steps"] = steps
    if p.get("readOnly"):
        row["read_only"] = True
    return row


def _snap(value: float, steps: int) -> float:
    if 1 < steps < CONTINUOUS:
        return round(value * (steps - 1)) / (steps - 1)
    return value


def _transport(s: dict, unit: Unit) -> dict:
    ppq = int(s.get("ppq", 960))
    return {"state": "playing" if s["playing"] else "stopped", "mode": "song" if s["songMode"] else "pattern",
            "position": _from_ticks(s["positionTicks"], unit, ppq), "unit": unit, "bpm": s["bpm"],
            "current_pattern": s.get("currentPattern"), "recording": s.get("recording", False)}


_NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
_PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def note_name(key: int) -> str:
    """MIDI key -> name with octave, middle C (60) = "C4"."""
    return f"{_NOTE_NAMES[key % 12]}{key // 12 - 1}"


def note_key(name: str) -> int:
    """A note name ("C4", "Bb2", "F#3", "Eb-1") -> MIDI key, middle C = C4 = 60."""
    import re
    m = re.fullmatch(r"\s*([A-Ga-g])([#b♯♭]*)(-?\d+)\s*", str(name))
    if not m:
        raise LynxError(f"not a note name: {name!r} (e.g. \"C4\" = 60, \"Bb2\", \"F#3\")", "invalid")
    letter, acc, octave = m.groups()
    key = (int(octave) + 1) * 12 + _PITCH[letter.upper()] + acc.count("#") + acc.count("♯") - acc.count("b") - acc.count("♭")
    if not 0 <= key <= 127:
        raise LynxError(f"{name!r} is outside MIDI keys 0..127", "invalid")
    return key


def _all_clips() -> dict[str, Any]:
    """playlist.inspect with every clip (it pages at most 1000 at a time)."""
    first = client.call("playlist.inspect", {"offset": 0, "limit": 1000})
    clips = list(first["clips"])
    while len(clips) < first["totalClips"]:
        page = client.call("playlist.inspect", {"offset": len(clips), "limit": 1000})
        if not page["clips"]:
            break
        clips += page["clips"]
    first["clips"] = clips
    return first


def _bars(ticks: float, bar: int) -> str:
    """A tick position as a 1-based bar number ("41", or "40.5" mid-bar)."""
    b = ticks / bar + 1
    return str(int(b)) if abs(b - round(b)) < 1e-6 else f"{b:.2f}".rstrip("0").rstrip(".")


def _span(a: float, b: float, bar: int) -> str:
    """Clip ticks [a, b) as bars: "9-24" when it fills whole bars, else start and end positions ("8.45-8.7")."""
    if abs(a % bar) < 1 and abs(b % bar) < 1 and b - a >= bar:
        first, last = int(a // bar) + 1, int(round(b / bar))
        return str(first) if first == last else f"{first}-{last}"
    return f"{_bars(a, bar)}-{_bars(b, bar)}"


def _summary(s: dict, pl: dict) -> dict:
    """get_project_state(detail="summary"): what an agent needs to understand the song, defaults left out."""
    bar, ppq = s["barTicks"], s["ppq"]
    pnames = {p["index"]: p["name"] for p in s["patterns"]}
    cnames = {c["index"]: c["name"] for c in s["channels"]}
    anames = {a["index"]: a["name"] for a in pl.get("automations", [])}

    def source(c: dict) -> str:
        if c["kind"] == "pattern":
            return pnames.get(c["pattern"], f"pattern {c['pattern']}")
        if c["kind"] == "audio":
            return "audio: " + cnames.get(c["channel"], f"channel {c['channel']}")
        return "automation: " + anames.get(c.get("automation", -1), f"#{c.get('automation')}")

    by_track: dict[int, list[dict]] = {}
    for c in pl["clips"]:
        by_track.setdefault(c["track"], []).append(c)
    tracks = []
    track_rows = {t["index"]: t for t in pl["tracks"]}
    for i in sorted(set(by_track) | {t["index"] for t in pl["tracks"] if t["name"] or t["muted"]}):
        t = track_rows.get(i, {"name": "", "muted": False})
        runs: list[list] = []  # [source, start, end, muted, clip count]; repeats within a bar of each other join
        for c in sorted(by_track.get(i, []), key=lambda c: c["start"]):
            src, end = source(c), c["start"] + c["length"]
            if runs and runs[-1][0] == src and -bar < c["start"] - runs[-1][2] < bar and runs[-1][3] == c["muted"]:
                runs[-1][2] = max(runs[-1][2], end)
                runs[-1][4] += 1
            else:
                runs.append([src, c["start"], end, c["muted"], 1])
        row: dict[str, Any] = {"index": i, "name": t["name"] or f"Track {i + 1}"}
        if t["muted"]:
            row["muted"] = True
        clips: dict[str, list[str]] = {}  # source -> its runs as bars, in order
        for src, a, b, m, n in runs:
            clips.setdefault(src, []).append(_span(a, b, bar) + (f" ({n} clips)" if n > 1 else "") + (" (muted)" if m else ""))
        row["clips"] = clips
        tracks.append(row)

    # the song's form: bar ranges over which the same parts sound (unmuted pattern and audio clips on tracks that are
    # switched on, counted in a bar when they cover at least half of it, so one-shot effects do not split it). Each
    # section after the first lists only what comes in and what drops out.
    sounding = [c for c in pl["clips"] if c["kind"] != "automation" and not c["muted"]
                and not track_rows.get(c["track"], {}).get("muted")]
    form: list[dict] = []
    if sounding:
        song_end = max(c["start"] + c["length"] for c in sounding)
        sections: list[list] = []  # [first bar, last bar, parts]
        for b in range(int(-(-song_end // bar))):
            a, z = b * bar, (b + 1) * bar
            cover: dict[str, float] = {}
            for c in sounding:
                o = min(z, c["start"] + c["length"]) - max(a, c["start"])
                if o > 0:
                    cover[source(c)] = cover.get(source(c), 0) + o
            parts = frozenset(k for k, v in cover.items() if v >= bar / 2)
            if sections and sections[-1][2] == parts:
                sections[-1][1] = b + 1
            else:
                sections.append([b + 1, b + 1, parts])
        prev: frozenset = frozenset()
        for first, last, parts in sections:
            row: dict[str, Any] = {"bars": f"{first}-{last}" if first != last else str(first)}
            if not form:
                row["parts"] = sorted(parts) or ["(silence)"]
            else:
                if parts - prev:
                    row["in"] = sorted(parts - prev)
                if prev - parts:
                    row["out"] = sorted(prev - parts)
                if not parts:
                    row["parts"] = ["(silence)"]
            form.append(row)
            prev = parts

    channels = []
    for c in s["channels"]:
        row = {"index": c["index"], "name": c["name"], "instrument": c["instrument"], "mixer": c["mixer"]}
        if abs(c["volume"] - 0.78125) > 1e-3:
            row["volume"] = round(c["volume"], 3)
        if abs(c["pan"]) > 1e-3:
            row["pan"] = round(c["pan"], 3)
        if c["muted"]:
            row["muted"] = True
        channels.append(row)
    used_mixer = {0} | {c["mixer"] for c in s["channels"]}
    mixer = []
    for m in s["mixer"]:
        default_name = not m["name"] or m["name"] in (f"Insert {m['index']}", "Master")
        if m["index"] not in used_mixer and default_name and abs(m["volume"] - 0.8) < 0.05 and not m["muted"] \
                and not m["solo"] and abs(m["pan"]) < 1e-3:
            continue
        row = {"index": m["index"], "name": m["name"]}
        if abs(m["volume"] - 0.8) > 0.01:
            row["volume"] = round(m["volume"], 3)
        if abs(m["pan"]) > 1e-3:
            row["pan"] = round(m["pan"], 3)
        if m["muted"]:
            row["muted"] = True
        if m["solo"]:
            row["solo"] = True
        mixer.append(row)
    return {
        "project": s["project"], "revision": s.get("revision"), "bpm": s["bpm"],
        "meter": f"{s['beatsPerBar']}/{s['beatUnit']}", "mode": "song" if s["songMode"] else "pattern",
        "currentPattern": s["currentPattern"], "playing": s["playing"],
        "channels": channels,
        "patterns": [{"index": p["index"], "name": p["name"],
                      "beats": round(p["effectiveLengthTicks"] / ppq, 4), "notes": p["noteCount"]} for p in s["patterns"]],
        "form": form, "tracks": tracks, "mixer": mixer,
        "clipsTotal": pl["totalClips"],
        "note": "Bars are 1-based; form sections after the first list the parts that come in and drop out. "
                "detail='full' gives ids, clipIds, raw ticks and every mixer track.",
    }


def _compact_note(n: dict, unit: Unit, ppq: int, with_channel: bool) -> dict:
    out: dict[str, Any] = {"position": round(_from_ticks(n["start"], unit, ppq), 4),
                           "length": round(_from_ticks(n["length"], unit, ppq), 4),
                           "key": n["key"], "note": note_name(n["key"])}
    if with_channel:
        out["channel"] = n["channel"]
    if abs(n["velocity"] - NOTE_DEFAULTS["velocity"]) > 0.005:
        out["velocity"] = round(n["velocity"], 3)
    for k, d in NOTE_DEFAULTS.items():
        if k in ("start", "length", "channel", "key", "velocity") or k not in n:
            continue
        if (abs(n[k] - d) > 1e-6) if isinstance(d, float) else n[k] != d:
            out[k] = n[k]
    expr = n.get("expression")
    if expr and any(expr.get(k) for k in ("pitch", "timbre", "pressure")):
        out["expression"] = expr
    return out


def _theory_notes(s: dict, pattern: Ref, channel: Ref | None) -> tuple[dict, list]:
    """The unmuted notes of `pattern` (only `channel`'s when given) as theory.Note, and the pattern's row."""
    p = _pattern(s, pattern)
    ci = _channel(s, channel)["index"] if channel is not None else None
    notes = [theory.Note(n["start"], n["length"], n["key"]) for n in _all_notes(p["index"])
             if not n.get("muted") and (ci is None or n["channel"] == ci)]
    return p, notes


# channels whose notes are drum hits, not pitches: LYNX's drum instruments and sample players (one-shots)
_DRUMS = {"sampler", "audioClip", "native:0", "native:1", "native:2", "native:3"}


def _song_key(s: dict) -> tuple[int, str, float]:
    """The song's key from every pattern's unmuted notes on pitched channels (not drum or sample channels)."""
    pitched = {c["index"] for c in s["channels"] if c["instrument"] not in _DRUMS}
    notes = []
    for p in s["patterns"]:
        if p["noteCount"]:
            notes += [theory.Note(n["start"], n["length"], n["key"]) for n in _all_notes(p["index"])
                      if not n.get("muted") and n["channel"] in pitched]
    return theory.detect_key(notes)


def _parse_key(key: str) -> tuple[int, str]:
    """ "Db major", "Bb minor", "Bbm", "F#", "c minor" -> (tonic pitch class, mode)."""
    m = re.fullmatch(r"\s*([A-Ga-g][#b]?)\s*(m|min|minor|maj|major)?\s*", key)
    if not m:
        raise LynxError(f"not a key: {key!r} (e.g. \"Db major\", \"Bb minor\")", "invalid")
    tonic = note_key(m.group(1)[0].upper() + m.group(1)[1:] + "4") % 12
    return tonic, "minor" if m.group(2) in ("m", "min", "minor") else "major"


def _bar_beat(t: int, bar: int, ppq: int) -> str:
    beat = (t % bar) / ppq + 1
    return f"{t // bar + 1}:{beat:g}" if abs(beat - round(beat)) > 1e-6 else f"{t // bar + 1}:{int(round(beat))}"


def _chord_timeline(notes: list, length: int, bar: int, ppq: int, window: str) -> list[tuple[int, int, Any]]:
    """[(start, end, Chord)] with neighbours that name the same chord merged."""
    out: list[list] = []
    for a, b in theory.segments(notes, length, bar, ppq, window):
        c = theory.name_chord(notes, a, b)
        if c is None:
            continue
        if out and out[-1][2].name() == c.name() and out[-1][1] == a:
            out[-1][1] = b
        else:
            out.append([a, b, c])
    return [tuple(x) for x in out]


def _remap_delete(doc: dict, kind: Literal["channel", "pattern"], index: int) -> list[dict]:
    """JSON Patch ops that delete channel/pattern `index` from the native document and renumber what refers to the
    ones after it: notes' channels, and playlist clips (pattern clips' patterns, audio clips' channels). Refuses
    documents with references this does not know how to renumber."""
    unknown = [k for k in ("automations", "arrangements", "grooves") if doc.get(k)]
    if unknown:
        raise LynxError(f"deleting a {kind} is not supported yet in projects with {', '.join(unknown)}; "
                        "delete it in LYNX SHARE's window", "invalid")
    ops: list[dict] = []
    clips = doc.get("playlist", [])
    kept = []
    for c in clips:
        is_pattern, source = (c[5] == 0 if len(c) > 5 else True), (c[6] if len(c) > 6 else -1)
        if kind == "pattern" and is_pattern:
            if c[0] == index:
                continue
            if c[0] > index:
                c = [c[0] - 1, *c[1:]]
        if kind == "channel" and len(c) > 6 and c[5] == 1:
            if source == index:
                continue
            if source > index:
                c = [*c[:6], source - 1, *c[7:]]
        kept.append(c)
    if kept != clips:
        ops.append({"op": "replace", "path": "/playlist", "value": kept})
    if kind == "channel":
        for pi, p in enumerate(doc.get("patterns", [])):
            notes = p.get("notes", [])
            new = [[*n[:2], n[2] - 1 if n[2] > index else n[2], *n[3:]] for n in notes if n[2] != index]
            if new != notes:
                ops.append({"op": "replace", "path": f"/patterns/{pi}/notes", "value": new})
        ops.append({"op": "remove", "path": f"/channels/{index}"})
    else:
        ops.append({"op": "remove", "path": f"/patterns/{index}"})
        cur = doc.get("currentPattern", 0)
        if cur > index or cur == len(doc["patterns"]) - 1:
            ops.append({"op": "replace", "path": "/currentPattern", "value": max(0, cur - 1)})
    if len(ops) > 128:
        raise LynxError(f"this delete needs {len(ops)} document changes (the limit is 128)", "limit")
    return ops


# ---- the server -------------------------------------------------------------------------------------------------
def build_app() -> MCPServer:
    mcp = MCPServer("lynx-share", instructions=INSTRUCTIONS)

    # ---- connection -----------------------------------------------------------------------------------------
    @mcp.tool()
    def lynx_launch(project: str | None = None) -> dict:
        """Start LYNX SHARE (with its window) with Remote Control on. Does nothing if it is already reachable.

        project: a .lynx file to open (otherwise the demo song loads).
        """
        if client.connected():
            return {"running": True, "already": True}
        exe = _binary()
        if not os.access(exe, os.X_OK):
            raise LynxError(f"LYNX SHARE's binary was not found at {exe}; set LYNX_BIN to it (see the README)")
        args = [exe]
        if project:
            p = Path(project).expanduser().resolve()  # LYNX opens only its first argument, and only an absolute path
            if not p.is_file():
                raise LynxError(f"no such project file: {p}")
            args.append(str(p))
        log_path = Path(os.environ.get("TMPDIR", "/tmp")) / "lynx-share-mcp-app.log"
        env = {**os.environ, "LYNX_CONTROL_ENABLED": "1"}
        with open(log_path, "ab") as out:
            subprocess.Popen(args, stdout=out, stderr=out, stdin=subprocess.DEVNULL, start_new_session=True, env=env)
        deadline = time.time() + 30
        while time.time() < deadline:
            time.sleep(0.5)
            if client.connected():
                return {"running": True, "project": args[1] if project else None, "log": str(log_path)}
        raise LynxError(f"LYNX SHARE did not turn on Remote Control within 30 s; see {log_path}. If LYNX SHARE was "
                        "already open, turn on Settings > General > Remote control there instead.")

    @mcp.tool()
    def lynx_status() -> dict:
        """Whether LYNX SHARE is reachable; its version, the open project, the transport and undo availability."""
        s = client.call("status")
        return {"app_version": s["appVersion"], "project": s["project"], "transport": _transport(s, "beats"),
                "can_undo": s["canUndo"], "can_redo": s["canRedo"], "revision": s["revision"],
                "channels": s["channelCount"], "patterns": s["patternCount"]}

    # ---- reading --------------------------------------------------------------------------------------------
    @mcp.tool()
    def get_project_state(detail: Literal["summary", "full"] = "summary") -> dict:
        """The project. detail="summary" (default): tempo, meter, mode; channels (index, id, name, instrument,
        mixer track; volume/pan/muted only when not default); patterns (index, id, name, length in beats, note
        count); the song's "form" (bar ranges and the parts sounding in each); playlist tracks with their clips as
        runs by source ({"Bass": ["41-72 (8 clips)"]}); the mixer tracks in use. Bars are 1-based.
        detail="full": everything with raw ticks - every clip (clipId, kind, pattern, channel, track, start, length,
        offset, muted), every playlist track (index, name, muted: the header's switch) and every mixer track."""
        s = _session()
        pl = _all_clips()
        if detail == "summary":
            return _summary(s, pl)
        clips = [{k: c[k] for k in ("clipId", "kind", "pattern", "channel", "track", "start", "length", "offset",
                                    "muted")} for c in pl["clips"]]
        return {"ppq": s["ppq"], "bpm": s["bpm"], "beatsPerBar": s["beatsPerBar"], "beatUnit": s["beatUnit"],
                "barTicks": s["barTicks"], "mode": "song" if s["songMode"] else "pattern",
                "currentPattern": s["currentPattern"], "playing": s["playing"], "project": s["project"],
                "channels": s["channels"], "patterns": s["patterns"], "clips": clips,
                "clipsTotal": pl["totalClips"], "playlistTracks": len(pl["tracks"]),
                "tracks": [{"index": t["index"], "name": t["name"], "muted": t["muted"]} for t in pl["tracks"]],
                "mixer": s["mixer"]}

    @mcp.tool()
    def get_notes(pattern: Ref, unit: Unit = "beats", channel: Ref | None = None,
                  format: Literal["compact", "full"] = "compact") -> dict:
        """The notes of `pattern` (id, name or index), sorted by position. channel: only that channel's notes.
        format="compact" (default): position, length, key and its name ("Bb2", middle C = C4), channel index, and
        any other field only when it is not its default (velocity 0.78, pan 0, muted false, ...); the result can be
        passed back to write_notes. format="full": every LYNX note field."""
        s = _session()
        p = _pattern(s, pattern)
        notes = sorted(_all_notes(p["index"]), key=lambda n: (n["start"], n["key"]))
        if channel is not None:
            ci = _channel(s, channel)["index"]
            notes = [n for n in notes if n["channel"] == ci]
        head = {"pattern": p["patternId"], "name": p["name"], "unit": unit,
                "length": _from_ticks(p["effectiveLengthTicks"], unit, s["ppq"])}
        if format == "compact":
            chans = sorted({n["channel"] for n in notes})
            one = len(chans) == 1
            names = {c["index"]: c["name"] for c in s["channels"]}
            return {**head, "channels": {str(c): names.get(c, "?") for c in chans},
                    **({"channel": chans[0]} if one else {}),
                    "notes": [_compact_note(n, unit, s["ppq"], not one) for n in notes]}
        out = []
        for n in notes:
            n = dict(n)
            n["position"] = _from_ticks(n.pop("start"), unit, s["ppq"])
            n["length"] = _from_ticks(n["length"], unit, s["ppq"])
            out.append(n)
        return {**head, "notes": out}

    @mcp.tool()
    def analyze_pattern(pattern: Ref, channel: Ref | None = None, window: Literal["auto", "bar", "half", "beat"] = "auto",
                        key: str | None = None) -> dict:
        """The harmony of `pattern` (only `channel`'s notes when given - pass it when drums share the pattern): the
        song's key (detected from all pitched patterns), and each chord with where it sounds (bar:beat, 1-based), its notes and its Roman numeral, plus the
        progression on one line. window="auto" names a chord at each chord attack (or per bar for a melody); "bar",
        "half" or "beat" use fixed windows. key: e.g. "Db major" or "Bb minor" instead of detecting it."""
        s = _session()
        p, notes = _theory_notes(s, pattern, channel)
        if not notes:
            raise LynxError(f"pattern {p['name']!r} has no notes" + (" on that channel" if channel is not None else ""),
                            "invalid")
        bar, ppq = s["barTicks"], s["ppq"]
        if key:
            tonic, mode = _parse_key(key)
            confidence = None
        else:
            tonic, mode, confidence = _song_key(s)
        flats = theory.uses_flats(tonic, mode)
        groups = theory.onset_groups(notes, ppq // 16)
        line = sum(1 for _, g in groups if len({n.key % 12 for n in g}) >= 2) < len(groups) / 2  # a melody, bass or arp
        chords = []
        for a, b, c in _chord_timeline(notes, p["effectiveLengthTicks"], bar, ppq, window):
            sounding = sorted({n.key for n in notes if min(b, n.end) - max(a, n.start) > 0})
            row = {"at": _bar_beat(a, bar, ppq), "beats": round((b - a) / ppq, 3), "chord": c.name(flats),
                   "roman": theory.roman(c, tonic, mode), "notes": [theory.note_label(k, flats) for k in sounding]}
            if c.fit < 0.85:
                row["fit"] = c.fit  # part of what sounds is outside the chord (passing notes, or an unclear chord)
            chords.append(row)
        return {"pattern": p["name"], "key": f"{theory.pc_name(tonic, flats)} {mode}",
                "key_from": "given" if key else "the song (all pitched patterns)",
                **({"key_confidence": confidence} if confidence is not None else {}),
                **({"single_line": "mostly one note at a time (a melody, bass line or arpeggio): the chord names are guesses from each window's notes; "
                                   "check it against the chord pattern with check_bass instead"} if line else {}),
                "progression": " - ".join(c["chord"] for c in chords) or "(no chords: never two pitches at once)",
                "romans": " - ".join(c["roman"] for c in chords), "chords": chords,
                "note": "at = bar:beat (1-based); fit < 0.85 means some sounding notes are outside the chord."}

    @mcp.tool()
    def check_bass(bass_pattern: Ref, chords_pattern: Ref | None = None, bass_channel: Ref | None = None,
                   chords_channel: Ref | None = None) -> dict:
        """Check each bass note against the chord sounding above it. The chords come from `chords_pattern` (default:
        the bass pattern itself; then give bass_channel and chords_channel to tell the parts apart). A chords pattern
        shorter than the bass pattern repeats under it. Lists the notes that are not chord tones (a short one may be
        a deliberate passing note; a long one usually clashes) and counts the rest by role (root, 3rd, 5th, 7th...)."""
        s = _session()
        if chords_pattern is None and (bass_channel is None or chords_channel is None):
            raise LynxError("give chords_pattern, or bass_channel and chords_channel for one pattern holding both",
                            "invalid")
        bp, bass = _theory_notes(s, bass_pattern, bass_channel)
        cp, chord_notes = _theory_notes(s, chords_pattern if chords_pattern is not None else bass_pattern,
                                        chords_channel)
        if not bass or not chord_notes:
            raise LynxError("no bass notes" if not bass else "no chord notes", "invalid")
        bar, ppq = s["barTicks"], s["ppq"]
        length = max(cp["effectiveLengthTicks"], max(n.end for n in chord_notes))
        timeline = _chord_timeline(chord_notes, length, bar, ppq, "auto")
        tonic, mode, _ = _song_key(s)
        flats = theory.uses_flats(tonic, mode)
        roles: dict[str, int] = {}
        flagged = []
        for n in sorted(bass, key=lambda n: n.start):
            t = n.start % length
            here = next((c for a, b, c in timeline if a <= t < b), None)
            if here is None:
                roles["no chord"] = roles.get("no chord", 0) + 1
                continue
            role = theory.chord_role(n.key % 12, here)
            if role:
                roles[role] = roles.get(role, 0) + 1
                continue
            short = n.length <= ppq
            flagged.append({"at": _bar_beat(n.start, bar, ppq), "note": theory.note_label(n.key, flats),
                            "beats": round(n.length / ppq, 3), "chord": here.name(flats),
                            "verdict": "passing note? (short)" if short else "clash: not in the chord"})
        return {"bass": bp["name"], "chords": cp["name"], "key": f"{theory.pc_name(tonic, flats)} {mode}",
                "bass_notes": len(bass), "chord_tones": roles, "outside_the_chord": flagged,
                "ok": not any(f["verdict"].startswith("clash") for f in flagged)}

    @mcp.tool()
    def list_instruments(query: str | None = None) -> dict:
        """The instruments a channel can use: LYNX's built-in ones (Synth, Kick, Snare, Hat, Clap, 3x Osc, ...) and
        scanned plugins (VST3/AU/CLAP, e.g. Serum 2). add_channel takes a name from here. query: filter by name."""
        found, offset = [], 0
        while True:
            page = client.call("instrument.catalog", {"query": query, "offset": offset, "limit": 256})
            found += page["instruments"]
            offset += len(page["instruments"])
            if not page["instruments"] or offset >= page["count"]:
                break
        return {"instruments": [{"name": i["name"], "type": i["type"], "format": i.get("format"),
                                 "manufacturer": i.get("manufacturer"), "available": i.get("available", True)}
                                for i in found]}

    # ---- notes ----------------------------------------------------------------------------------------------
    @mcp.tool()
    def write_notes(pattern: Ref, notes: list[dict], channel: Ref | None = None, replace: bool = True,
                    unit: Unit = "beats") -> dict:
        """Write notes into `pattern`.

        notes: [{"position": 0, "length": 0.5, "key": 60, "velocity": 0.8, "pan": 0, "channel": ...}, ...];
        a note may give "note": "Bb2" (middle C = C4) instead of "key";
        position/length in `unit` (beats by default). `channel` (id, name or index) fills in notes that leave theirs
        out. replace=True: these become the notes of `channel` in the pattern (or all of its notes when channel is
        None); replace=False: they are added to what is there. Other LYNX note fields (muted, slide, porta,
        finePitch, chance, ...) may be given too. Works while playing when LYNX reports the notesWhilePlaying
        capability (remote-api-ui builds); otherwise stop first.
        """
        s = _session()
        p = _pattern(s, pattern)
        ci = _channel(s, channel)["index"] if channel is not None else None
        new = []
        for n in notes:
            n = dict(n)
            if "channel" in n:
                n["channel"] = _channel(s, n["channel"])["index"]
            elif ci is None:
                raise LynxError("each note needs a `channel`, or give `channel` for all of them", "invalid")
            else:
                n["channel"] = ci
            if "note" in n:
                k = note_key(n.pop("note"))
                if "key" in n and n["key"] != k:
                    raise LynxError(f"note {note_name(k)} and key {n['key']} disagree", "invalid")
                n["key"] = k
            n["start"] = _to_ticks(n.pop("position", 0), unit, s["ppq"])
            n["length"] = _to_ticks(n["length"], unit, s["ppq"]) if "length" in n else s["ppq"] // 4
            unknown = set(n) - set(NOTE_DEFAULTS) - {"expression"}
            if unknown:
                raise LynxError(f"unknown note fields: {sorted(unknown)}", "invalid")
            new.append({**NOTE_DEFAULTS, **n})
        old = _all_notes(p["index"])
        if replace:
            kept = [] if ci is None else [x for x in old if x["channel"] != ci]
        else:
            kept = old
        notes_out = kept + new
        if any("expression" in x for x in old):
            notes_out = [{"expression": NO_EXPRESSION, **x} for x in notes_out]
        try:
            r = client.write("pattern.replace_notes", {"index": p["index"], "notes": notes_out}, observed=s)
        except LynxError as e:
            if "expression" not in str(e) or all("expression" in x for x in notes_out):
                raise
            # A refused edit changed nothing: send again with every note's expression (newer LYNX).
            notes_out = [{"expression": NO_EXPRESSION, **x} for x in notes_out]
            r = client.write("pattern.replace_notes", {"index": p["index"], "notes": notes_out}, observed=s)
        return {"pattern": p["patternId"], "written": len(new), "replaced": replace, "total_notes": r["noteCount"]}

    @mcp.tool()
    def clear_notes(pattern: Ref, channel: Ref | None = None) -> dict:
        """Remove the notes of `channel` from `pattern` (or all of its notes when channel is None). Works while
        playing when LYNX reports the notesWhilePlaying capability."""
        s = _session()
        p = _pattern(s, pattern)
        kept = []
        if channel is not None:
            ci = _channel(s, channel)["index"]
            kept = [n for n in _all_notes(p["index"]) if n["channel"] != ci]
        client.write("pattern.replace_notes", {"index": p["index"], "notes": kept}, observed=s)
        return {"pattern": p["patternId"], "cleared": True, "remaining": len(kept)}

    # ---- channels -------------------------------------------------------------------------------------------
    @mcp.tool()
    def add_channel(instrument: str = "Synth", name: str | None = None, mixer_track: int | None = None) -> dict:
        """Add a channel played by `instrument`, a name from list_instruments (e.g. "Synth", "Kick", "Serum 2").
        mixer_track: a mixer track index to route it to (default: a new or free insert). Returns its id."""
        inst = _instrument(instrument)
        r = client.write("channel.create", {"instrumentId": inst["instrumentId"], "name": name,
                                            "mixerIndex": mixer_track})
        s = _session()
        ch = s["channels"][r["channelIndex"]]
        return {"channel": ch["channelId"], "index": ch["index"], "name": ch["name"], "instrument": inst["name"],
                "format": inst.get("format"), "mixer_track": r.get("mixerIndex")}

    @mcp.tool()
    def set_channel(channel: Ref, name: str | None = None, volume: float | None = None, pan: float | None = None,
                    muted: bool | None = None, mixer_track: int | None = None) -> dict:
        """Change `channel` (id, name or index): volume 0..1, pan -1..1, muted, name, mixer_track (an index). Only
        the fields given change (a rename or re-route is its own undo step)."""
        s = _session()
        ch = _channel(s, channel)
        if volume is not None or pan is not None or muted is not None:
            # Levels are idempotent: when the project moved on between the read and the write (a plugin that just
            # loaded publishing its state, a click in the window), read again and send the same values.
            for attempt in range(3):
                try:
                    client.write("channel.set", {"index": ch["index"], "volume": volume, "pan": pan, "muted": muted},
                                 observed=s)
                    break
                except LynxError as e:
                    if e.code != "changed" or attempt == 2:
                        raise
                    s = _session()
                    ch = _channel(s, ch["channelId"])
        if name is not None or mixer_track is not None:
            doc, snap = client.read_project()
            patch = []
            if name is not None:
                patch.append({"op": "replace", "path": f"/channels/{ch['index']}/name", "value": name})
            if mixer_track is not None:
                patch.append({"op": "replace", "path": f"/channels/{ch['index']}/mixer", "value": mixer_track})
            client.edit_project(patch, snap)
        return {"channel": ch["channelId"]}

    @mcp.tool()
    def delete_channel(channel: Ref) -> dict:
        """Delete `channel` (id, name or index) with its notes and audio clips. One undo step. On a LYNX with
        channel.delete (calvinw/LYNX-SHARE remote-api-ui) this is the Channel rack's own Delete (any project, also
        while playing); a stock release edits the project document, which refuses projects with arrangements,
        automations or grooves."""
        s = _session()
        ch = _channel(s, channel)
        if "channel.delete" in _operations():
            client.write("channel.delete", {"index": ch["index"]}, observed=s)
            return {"deleted": ch["channelId"], "name": ch["name"]}
        doc, snap = client.read_project()
        if doc["channels"][ch["index"]].get("uid") != ch["channelId"]:
            raise LynxError("the project changed while reading it; try again", "changed")
        client.edit_project(_remap_delete(doc, "channel", ch["index"]), snap)
        return {"deleted": ch["channelId"], "name": ch["name"]}

    # ---- plugin sounds --------------------------------------------------------------------------------------
    @mcp.tool()
    def replace_instrument(channel: Ref, instrument: str, name: str | None = None) -> dict:
        """Give `channel` another instrument (a name from list_instruments, e.g. "Serum 2", "3x Osc") and keep its
        notes, index, mixer track and identity - to try another sound on the same part. name: rename it too."""
        s = _session()
        ch = _channel(s, channel)
        inst = _instrument(instrument)
        client.write("instrument.replace", {"instrumentId": inst["instrumentId"], "channelIndex": ch["index"],
                                            **({"name": name} if name else {})}, observed=s)
        now = _session()["channels"][ch["index"]]
        return {"channel": now["channelId"], "index": now["index"], "name": now["name"], "instrument": inst["name"],
                "format": inst.get("format")}

    @mcp.tool()
    def list_effects(query: str | None = None) -> dict:
        """The effects a mixer track can hold: LYNX's own (type native, e.g. "Reeverb 2", "Fruity Delay 3",
        "Parametric EQ", "Fruity Limiter", "Compressor") and scanned plugins. add_effect takes a name from here.
        query: filter by name or maker."""
        found, offset = [], 0
        while True:
            page = client.call("effect.catalog", {**({"query": query} if query else {}), "offset": offset, "limit": 512})
            found += page["effects"]
            if "nextOffset" not in page:
                break
            offset = page["nextOffset"]
        return {"effects": [{"name": e["name"], "type": e["type"], **({"format": e["format"]} if e.get("format") else {}),
                             **({"manufacturer": e["manufacturer"]} if e.get("manufacturer") else {})} for e in found]}

    @mcp.tool()
    def get_effects(mixer_track: int | None = None) -> dict:
        """The effects on mixer tracks, by track: slot, name, type (native or hosted), parameter count. Their
        parameters: plugin_params(mixer_track=..., slot=...). mixer_track: only that track."""
        s = _session()
        devices = client.call("plugin.inspect", {})["devices"]
        names = {m["index"]: m["name"] for m in s["mixer"]}
        tracks: dict[int, list] = {}
        for d in devices:
            t = d["target"]
            if t.get("kind") != "effect" or (mixer_track is not None and t["mixerIndex"] != mixer_track):
                continue
            tracks.setdefault(t["mixerIndex"], []).append(
                {"slot": t["effectIndex"], "name": d.get("name"), "type": d.get("type"),
                 "parameters": d.get("parameterCount"), **({} if d.get("available", True) else {"available": False})})
        return {"mixer_tracks": [{"mixer_track": m, "name": names.get(m, ""), "effects": fx}
                                 for m, fx in sorted(tracks.items())]}

    @mcp.tool()
    def add_effect(mixer_track: int, effect: str, slot: int | None = None) -> dict:
        """Put `effect` (a name from list_effects, e.g. "Reeverb 2") on mixer track `mixer_track` (0 =
        master; a channel's track is its "mixer" in get_project_state). slot: where in the chain (default: last).
        Returns its slot, for plugin_params / set_plugin_params(mixer_track=..., slot=...)."""
        s = _session()
        if not 0 <= mixer_track < len(s["mixer"]):
            raise LynxError(f"no mixer track {mixer_track} (there are {len(s['mixer'])})", "invalid")
        fx = _effect(effect)
        r = client.write("effect.load", {"mixerIndex": mixer_track, "effectId": fx["effectId"],
                                         **({"effectIndex": slot} if slot is not None else {})}, observed=s)
        return {"mixer_track": mixer_track, "slot": r["target"]["effectIndex"], "effect": fx["name"], "type": fx["type"]}

    @mcp.tool()
    def remove_effect(mixer_track: int, slot: int) -> dict:
        """Remove the effect in `slot` of mixer track `mixer_track` (see get_effects)."""
        s = _session()
        client.write("effect.remove", {"mixerIndex": mixer_track, "effectIndex": slot}, observed=s)
        return {"removed": True, "mixer_track": mixer_track, "slot": slot}

    @mcp.tool()
    def plugin_params(channel: Ref | None = None, search: str | None = None, include_midi_cc: bool = False,
                      limit: int = 80, mixer_track: int | None = None, slot: int | None = None) -> dict:
        """The parameters of `channel`'s plugin instrument (e.g. Serum 2), or of the effect in `slot` of
        `mixer_track` (see get_effects; LYNX's own effects too): index, name, value (normalized 0..1),
        display (what it means, e.g. "425" Hz, "MG Low 12", "On"), steps (for switches/menus).

        search: words that must all appear in the name, case-insensitive (e.g. "filter 1", "env 1", "macro",
        "A uni"); a | separates alternatives ("cutoff|freq"). Serum 2 has ~2600 parameters, most of them per-MIDI-CC
        mappings that include_midi_cc=False hides."""
        s = _session()
        info, params = _all_params(_plugin_target(s, channel, mixer_track, slot))
        if not include_midi_cc:
            params = [p for p in params if not re.match(r"CC\d+ ", p["name"])]
        if search:
            alts = [a.lower().split() for a in search.split("|")]
            params = [p for p in params if any(all(w in p["name"].lower() for w in words) for words in alts)]
        rows = [_param_row(p) for p in params]
        return {"plugin": info["name"], "plugin_id": info.get("pluginId"), "parameter_count": info["parameterCount"],
                "matched": len(rows), "parameters": rows[:limit],
                **({"truncated": True} if len(rows) > limit else {})}

    @mcp.tool()
    def set_plugin_params(values: dict[str, float], channel: Ref | None = None, mixer_track: int | None = None,
                          slot: int | None = None) -> dict:
        """Set parameters of `channel`'s plugin instrument, or of the effect in `slot` of `mixer_track`, as ONE
        undo step. values: {parameter name or index:
        normalized value 0..1}, e.g. {"Filter 1 On": 1, "Filter 1 Freq": 0.3, "Macro 1": 0.7}. A parameter with
        steps snaps to the nearest one. Returns each parameter's new display value. A stock LYNX refuses it while
        playing; with editsWhilePlaying the knobs turn live on the running plugin (heard at once, kept by the next
        save, not an undo step)."""
        s = _session()
        target = _plugin_target(s, channel, mixer_track, slot)
        info, params = _all_params(target)
        by_name: dict[str, list[dict]] = {}
        for p in params:
            by_name.setdefault(p["name"].lower(), []).append(p)
        changes = []
        for key, value in values.items():
            if isinstance(key, int) or str(key).isdigit():
                i = int(key)
                if not 0 <= i < len(params):
                    raise LynxError(f"no parameter index {i} (there are {len(params)})", "invalid")
                p = params[i]
            else:
                found = by_name.get(str(key).lower(), [])
                if len(found) != 1:
                    near = [q["name"] for q in params if str(key).lower() in q["name"].lower()][:12]
                    raise LynxError(f"{'no' if not found else 'more than one'} parameter named {key!r}"
                                    + (f"; similar: {near}" if near else "; use plugin_params to search"), "invalid")
                p = found[0]
            if p.get("readOnly"):
                raise LynxError(f"{p['name']!r} is read-only", "invalid")
            if not 0 <= float(value) <= 1:
                raise LynxError(f"{p['name']!r}: values are normalized 0..1 (got {value})", "invalid")
            changes.append((p, _snap(float(value), p.get("numSteps", CONTINUOUS))))
        client.write("plugin.parameters_set", {"target": target, "parameters": [
            {"index": p["index"], "value": v, "expectedValue": p["value"]} for p, v in changes]}, observed=s)
        after = []
        for p, _ in changes:
            q = client.call("plugin.inspect", {"target": target, "offset": p["index"], "limit": 1})["parameters"][0]
            after.append(_param_row(q))
        return {"plugin": info["name"], "changed": after}

    # ---- patterns and playlist ------------------------------------------------------------------------------
    @mcp.tool()
    def add_pattern(name: str | None = None, bars: int | None = None) -> dict:
        """Add a pattern (it becomes the current one). bars: a fixed length in bars (default: follows its notes).
        Returns its id."""
        s = client.call("status")
        r = client.write("pattern.create", {"name": name, "lengthTicks": bars * s["barTicks"] if bars else None},
                         observed=s)
        return {"pattern": r["patternId"], "index": r["index"], "name": r["name"]}

    @mcp.tool()
    def clone_pattern(pattern: Ref, name: str | None = None) -> dict:
        """Copy `pattern` (id, name or index) with all its notes, right after it - the start of a variation.
        name: the copy's name (default: LYNX's). It becomes the current pattern; patterns after it shift by one."""
        s = _session()
        src = _pattern(s, pattern)
        r = client.write("pattern.clone", {"index": src["index"], **({"name": name} if name else {})}, observed=s)
        return {"pattern": r["patternId"], "index": r["index"], "name": r["name"], "copied_from": src["name"]}

    @mcp.tool()
    def rename_pattern(pattern: Ref, name: str) -> dict:
        """Rename `pattern` (id, name or index) to `name`."""
        s = _session()
        p = _pattern(s, pattern)
        client.write("pattern.set", {"index": p["index"], "name": name}, observed=s)
        return {"pattern": p["patternId"], "name": name}

    @mcp.tool()
    def delete_pattern(pattern: Ref) -> dict:
        """Delete `pattern` (id, name or index) and its playlist clips. One undo step. On a LYNX with
        pattern.delete (calvinw/LYNX-SHARE remote-api-ui) this is the Pattern menu's own Delete (any project, also
        while playing); a stock release edits the project document, which refuses projects with arrangements,
        automations or grooves."""
        s = _session()
        p = _pattern(s, pattern)
        if "pattern.delete" in _operations():
            client.write("pattern.delete", {"index": p["index"]}, observed=s)
            return {"deleted": p["patternId"], "name": p["name"]}
        doc, snap = client.read_project()
        if doc["patterns"][p["index"]].get("uid") != p["patternId"]:
            raise LynxError("the project changed while reading it; try again", "changed")
        client.edit_project(_remap_delete(doc, "pattern", p["index"]), snap)
        return {"deleted": p["patternId"], "name": p["name"]}

    @mcp.tool()
    def place_pattern(pattern: Ref, position: float, track: int = 0, length: float | None = None,
                      unit: Unit = "beats") -> dict:
        """Place `pattern` (id, name or index) in the playlist on track `track` (0-based) at `position`. length
        defaults to the pattern's own length. Returns the clip id."""
        s = _session()
        p = _pattern(s, pattern)
        ticks = _to_ticks(length, unit, s["ppq"]) if length is not None else p["effectiveLengthTicks"]
        r = client.write("playlist.edit", {"edits": [{"action": "add", "kind": "pattern", "pattern": p["index"],
                                                      "track": track, "start": _to_ticks(position, unit, s["ppq"]),
                                                      "length": ticks}]}, observed=s)
        return {"clip": r["createdClipIds"][0]}

    @mcp.tool()
    def delete_clip(clip: str) -> dict:
        """Remove playlist clip `clip` (a clipId from get_project_state)."""
        client.write("playlist.edit", {"edits": [{"action": "remove", "clipId": clip}]})
        return {"deleted": clip}

    @mcp.tool()
    def place_sample(sound: str | list[str] = "selected", position: float = 0, track: int = 0,
                     unit: Unit = "beats", reuse: bool = True) -> dict:
        """Drop a sample on the playlist as an AUDIO CLIP (a waveform, the sample's own length at the project
        tempo), exactly as dragging it from LYNX's Browser onto the Playlist does - not a Sampler channel playing a
        note. sound: "selected" (the file highlighted in LYNX's Browser, see selected_sound), a file path (e.g.
        from find_sounds kind="sample"), or a list of paths (placed on consecutive tracks). position: where it
        starts; track: 0-based playlist track. reuse: a sample already on the playlist plays through its existing
        audio-clip channel (False: a new channel per drop, as a mouse drop does). A MIDI file becomes pattern clips.
        One undo step; works while playing. Needs playlist.add_audio (calvinw/LYNX-SHARE remote-api-ui)."""
        _need("playlist.add_audio", "drop samples on the playlist")
        if isinstance(sound, str) and sound.strip().lower() == "selected":
            picked = selected_sound()
            if not picked["selected"] or picked["kind"] != "sample":
                raise LynxError("no sample is selected in LYNX's Browser (select an audio file there first; "
                                f"selected: {picked['kind']})", "invalid")
            paths = [picked["sound"]]
        else:
            paths = [sound] if isinstance(sound, str) else list(sound)
        paths = [str(Path(p).expanduser()) for p in paths]
        if track < 0:
            raise LynxError("track must be a 0-based index", "invalid")
        s = _session()
        args: dict[str, Any] = {"paths": paths, "track": track,
                                "startTicks": _to_ticks(position, unit, s["ppq"]), "reuse": reuse}
        r = client.write("playlist.add_audio", args, observed=s)
        clips = []
        for c in r["clips"]:
            row = {"kind": c["kind"], "track": c["track"],
                   "position": _from_ticks(c["startTicks"], unit, s["ppq"]),
                   "length": _from_ticks(c["lengthTicks"], unit, s["ppq"])}
            if "channelName" in c:
                row["channel"] = c["channelName"]
            if "pattern" in c:
                row["pattern"] = c["pattern"]
            clips.append(row)
        return {"clips": clips, "unit": unit}

    # ---- project settings -----------------------------------------------------------------------------------
    @mcp.tool()
    def set_tempo(bpm: float) -> dict:
        """Set the tempo (BPM)."""
        r = client.write("tempo.set", {"bpm": bpm})
        return {"bpm": r["bpm"]}

    @mcp.tool()
    def set_mixer_track(track: int, volume: float | None = None, pan: float | None = None,
                        muted: bool | None = None, solo: bool | None = None, name: str | None = None) -> dict:
        """Change mixer track `track` (0 = master): volume 0..1, pan -1..1, muted, solo; name renames it ("" gives
        back the default label; needs mixer.track, calvinw/LYNX-SHARE remote-api-ui)."""
        if name is not None:
            _need("mixer.track", "rename mixer tracks")
        if any(v is not None for v in (volume, pan, muted, solo)):
            client.write("mixer.set", {"index": track, "volume": volume, "pan": pan, "muted": muted, "solo": solo})
        elif name is None:
            raise LynxError("give volume, pan, muted, solo or name", "invalid")
        if name is not None:
            r = client.write("mixer.track", {"index": track, "name": name})
            return {"track": track, "name": r["name"]}
        return {"track": track}

    @mcp.tool()
    def get_mixer(include_unused: bool = False) -> dict:
        """The mixer's routing: each mixer track's name, level, pan, mute/solo, whether it goes to the Master
        ("toMaster", "masterLevel"), its sends to other mixer tracks ({"to", "level", "pre", "sidechainOnly"}), its
        effect count and the channels that feed it. include_unused=False lists only the Master and tracks in use. Needs
        mixer.inspect (calvinw/LYNX-SHARE remote-api-ui)."""
        _need("mixer.inspect", "read the mixer's routing")
        r = client.call("mixer.inspect", {"all": include_unused})
        return {"tracks": r["tracks"], "count": r["count"]}

    @mcp.tool()
    def route_mixer(from_track: int, to_track: int, enabled: bool = True, level: float | None = None,
                    pre: bool | None = None, only: bool = False, sidechain: bool = False) -> dict:
        """Route mixer track `from_track` (an insert, 1..) into `to_track` (0 = Master), as the Mixer's route
        switch and knob do. enabled=False removes that route (a track with no route left is silent).
        level: the route's knob, 0..1.9 (1 = full, the default for a new route; an existing route keeps its level
        unless given). pre=True: a pre-fader send (not to the Master). only=True: from_track stops sending anywhere
        else (e.g. route a group of tracks into a bus and off the Master). sidechain=True: a sidechain link instead
        (FL's "Sidechain to this track": a level-0 send, and every compressor/limiter on to_track without a side
        input listens to from_track) - add the compressor first, or after: it links either way.
        A route that would make a loop is refused. One undo step; works while playing. Needs mixer.route
        (calvinw/LYNX-SHARE remote-api-ui)."""
        _need("mixer.route", "route mixer tracks")
        args: dict = {"from": from_track, "to": to_track}
        if sidechain:
            args["sidechain"] = True
        else:
            args.update({"enabled": enabled, "level": level, "pre": pre, **({"only": True} if only else {})})
        r = client.write("mixer.route", args)
        return {k: v for k, v in r.items() if k not in ("revision", "projectId", "controlEpoch")}

    @mcp.tool()
    def set_track(track: int | list[int], muted: bool | None = None, solo: bool | None = None,
                  name: str | None = None) -> dict:
        """Switch playlist track(s) on or off - the track header's mute switch - or rename one. `track` is a
        0-based playlist track index (the user's "track 3" is index 2) or a list of them. muted=True silences a
        track's clips, False turns it back on. solo=True: only these tracks play (every other track with clips is
        muted); solo=False turns all tracks back on. name renames (a single track). One undo step. Works while
        playing on a LYNX whose status reports tracksWhilePlaying. Needs playlist.tracks (calvinw/LYNX-SHARE
        remote-api-ui); a stock release can only show the switches (get_project_state "tracks")."""
        _need("playlist.tracks", "switch playlist tracks on or off")
        wanted = [track] if isinstance(track, int) else list(track)
        if not wanted or any(t < 0 for t in wanted):
            raise LynxError("track must be a 0-based index or a list of them", "invalid")
        if name is not None and len(wanted) != 1:
            raise LynxError("give one track to rename", "invalid")
        def plan() -> list[dict]:
            edits: dict[int, dict] = {t: {"index": t} for t in wanted}
            if solo is not None:
                pl = client.call("playlist.inspect", {"limit": 1000})
                used = {c["track"] for c in pl["clips"]} | {t["index"] for t in pl["tracks"]}
                for t in used | set(wanted):
                    edits.setdefault(t, {"index": t})["muted"] = (t not in wanted) if solo else False
            elif muted is not None:
                for t in wanted:
                    edits[t]["muted"] = muted
            if name is not None:
                edits[wanted[0]]["name"] = name
            entries = [e for e in edits.values() if len(e) > 1]
            if not entries:
                raise LynxError("give muted, solo or name", "invalid")
            return sorted(entries, key=lambda e: e["index"])

        # Track switches are idempotent: when the project moved on between the read and the write (a plugin that
        # just loaded publishing its state, a click in the window), read again and send the same switches.
        for attempt in range(3):
            entries = plan()
            s = _session()  # the guard is taken right before the write
            try:
                r = client.write("playlist.tracks", {"tracks": entries}, observed=s)
                break
            except LynxError as e:
                if e.code != "changed" or attempt == 2:
                    raise
        return {"tracks": r["tracks"], "while_playing": r.get("whilePlaying", False)}

    # ---- transport ------------------------------------------------------------------------------------------
    def _extended() -> bool:
        """Whether this LYNX has the ui.select / project.save / transport.pause additions (calvinw/LYNX-SHARE's
        remote-api-ui branch); a stock release does not."""
        return "ui.select" in _operations()

    def _need(op: str, what: str) -> None:
        if op not in _operations():
            raise LynxError(f"this LYNX SHARE cannot {what} through Remote Control (no {op} operation); "
                            "ask the user to do it in the window", "invalid")

    def _show(mode: str | None, pattern: Ref | None) -> None:
        """Make `mode`/`pattern` current. A stock LYNX can only do it as a document edit (an undo step, stopped)."""
        if mode is None and pattern is None:
            return
        s = _session()
        patch = []
        if pattern is not None:
            p = _pattern(s, pattern)
            if p["index"] != s["currentPattern"]:
                patch.append({"op": "replace", "path": "/currentPattern", "value": p["index"]})
        if mode is not None and (mode == "song") != s["songMode"]:
            patch.append({"op": "replace", "path": "/mode", "value": mode})
        if patch:
            if s["playing"]:
                raise LynxError("stop playback before changing the mode or the current pattern", "busy")
            _, snap = client.read_project()
            client.edit_project(patch, snap)

    @mcp.tool()
    def play(mode: Literal["pattern", "song"] | None = None, pattern: Ref | None = None,
             from_position: float | None = None, unit: Unit = "beats") -> dict:
        """Start playback. mode: "pattern" loops the current pattern, "song" plays the playlist (default: as it is).
        pattern: make it the current pattern first. from_position: where to start (default: the playhead, e.g.
        where pause left it)."""
        if _extended():
            s = _session()
            args: dict[str, Any] = {"mode": mode}
            if pattern is not None:
                args["pattern"] = _pattern(s, pattern)["index"]
            if from_position is not None:
                args["fromTicks"] = _to_ticks(from_position, unit, s["ppq"])
            client.write("transport.play", args, observed=s)
            if from_position is not None:
                # LYNX's audio thread applies the jump on its next block: report the new position, not the old one
                target, window = args["fromTicks"], 2 * s["ppq"]
                for _ in range(25):
                    now = client.call("status")
                    if target <= now["positionTicks"] < target + window:
                        return _transport(now, unit)
                    time.sleep(0.02)
        else:
            if from_position is not None:
                _need("transport.pause", "start playback from a given position")
            _show(mode, pattern)
            client.write("transport.play")
        return _transport(client.call("status"), unit)

    @mcp.tool()
    def pause(unit: Unit = "beats") -> dict:
        """Stop playback but keep the playhead where it is (play resumes from there)."""
        _need("transport.pause", "pause")
        client.call("transport.pause")
        return _transport(client.call("status"), unit)

    @mcp.tool()
    def stop(unit: Unit = "beats") -> dict:
        """Stop playback."""
        client.call("transport.stop")
        return _transport(client.call("status"), unit)

    @mcp.tool()
    def transport_status(unit: Unit = "beats") -> dict:
        """Playing or stopped; pattern or song mode; the playhead position; the tempo; the current pattern."""
        return _transport(client.call("status"), unit)

    @mcp.tool()
    def listen(loops: int | None = None, seconds: float | None = None, last_seconds: float | None = None,
               pcm16: bool = False) -> dict:
        """Capture what LYNX's Master plays (after its fader: every unsaved instrument, effect, mixer and master
        level, as the user hears it) to a local stereo WAV, while playback goes on. Give at most one of:
        loops (1-8, default 1): the next whole pass(es) of the loop that is playing (the loop region, the whole song
        when it repeats, or the current pattern in Pattern mode); a pass already under way is skipped, so this waits
        up to one loop first. Playback must be running. seconds (up to 120): the next N seconds of the Master.
        last_seconds (up to 120): the newest N seconds LYNX's Audio logger remembers (Tools > Audio logger must be
        on; it works while stopped). Returns the WAV's absolute path (32-bit float), frames, seconds, levels, the
        loop's bounds and the joins between passes (wrapOffsets, in frames; for seconds also loopWraps, every pass
        start heard in the file, Song-mode wraps and Pattern-mode repetitions alike), latencySamples (the Master's
        delay compensation) and alignmentSamples (how far the capture was moved for it: loops = latency, seconds 0).
        pcm16=True also writes a 16-bit PCM copy
        (pcm16Path) for audio inputs that need one. The path is a file: to actually hear it, give the WAV to an
        audio-capable input; reading the numbers is not listening. Needs a calvinw/LYNX-SHARE remote-api-ui build with
        the "listen" capability."""
        try:
            args = listening.check_selector(loops, seconds, last_seconds)
        except ValueError as e:
            raise LynxError(str(e), "invalid") from None
        if "listen.start" not in _operations():
            raise LynxError("this LYNX SHARE cannot listen (no listen.start operation): it needs a calvinw/LYNX-SHARE "
                            "remote-api-ui build from after 2026-12-18 with the \"listen\" capability. Start that build "
                            "with lynx_launch (LYNX_BIN), or export the song to a WAV in the window", "invalid")
        import uuid
        args["requestId"] = uuid.uuid4().hex
        try:
            job = client.call("listen.start", args)
        except LynxError as e:
            if e.code is not None:
                raise
            job = client.call("listen.start", args)  # (the answer was lost: the same requestId gives the same job)
        if "loops" in args:
            budget = listening.MAX_SECONDS * 2 + 30.0  # (a pass to wait out, then the passes)
        elif "seconds" in args:
            budget = args["seconds"] + 30.0
        else:
            budget = 60.0
        deadline, done = time.monotonic() + budget, False
        try:
            while True:
                if job["state"] in ("ready", "failed", "cancelled"):
                    done = True
                    break
                if time.monotonic() > deadline:
                    break
                time.sleep(0.25)  # (the client's lock is free between calls: other tools may run)
                job = client.call("listen.status", {"jobId": job["jobId"]})
        finally:
            if not done:  # timed out here, or this call was interrupted: nothing keeps capturing
                try:
                    client.call("listen.cancel", {"jobId": job["jobId"]})
                except LynxError:
                    pass
        if not done:
            raise LynxError(f"listen: no result within {budget:.0f} s; the capture was cancelled", "failed")
        if job["state"] != "ready":
            raise LynxError(f"listen: {job.get('error', job['state'])}", job.get("code") or "failed")
        result = {k: v for k, v in job.items() if k not in ("requestId",)}
        if pcm16:
            result["pcm16Path"] = listening.pcm16_copy(job["path"])
        return result

    # ---- Playlist markers, sections and the loop (remote-api-ui "playlistMarkers") -------------------------------
    def _timeline() -> dict:
        if "playlist.timeline" not in _operations():
            raise LynxError("this LYNX SHARE has no Playlist marker controls (no playlist.timeline operation): it needs a "
                            "calvinw/LYNX-SHARE remote-api-ui build with the \"playlistMarkers\" capability. Start that "
                            "build with lynx_launch (LYNX_BIN)", "invalid")
        return client.call("playlist.timeline")

    def _marker_write(op: str, args: dict, seen: dict) -> dict:
        """A guarded marker / loop / seek, bound to the timeline it was planned from (never refreshed behind the
        caller's back: a changed project is refused, read again)."""
        args = {**args, "expectedArrangement": seen["arrangement"]["index"]}
        return client.write(op, args, observed=seen)

    def _checked(fn, *a, **k):
        try:
            return fn(*a, **k)
        except ValueError as e:
            raise LynxError(str(e), "invalid") from None

    @mcp.tool()
    def list_markers() -> dict:
        """The Playlist's time markers (index, tick, 1-based bar and beat, name, kind; only kind "marker" is
        editable), the sections they make (name, startBar..endBar inclusive, ticks [startTicks, endTicks)), the song's
        end, the stored loop range (and whether its switch is on), and what playback really follows right now
        (playback.kind: loopRegion, wholeSong, pattern, sectionOnce; its range; playing; position). Works playing or
        stopped."""
        return _timeline()

    @mcp.tool()
    def add_marker(name: str, bar: int | None = None, beat: int | None = None, tick: int | None = None) -> dict:
        """Add a plain named Playlist marker at bar (1-based) and beat (1-based, default 1), or at a raw tick. A
        name or a position that another plain marker already has is refused (never replaced). One undo step."""
        args = {"action": "add", "name": _checked(markers.name, name), **_checked(markers.position, bar, beat, tick)}
        return _marker_write("playlist.marker", args, _timeline())

    @mcp.tool()
    def rename_marker(marker: str | dict, new_name: str) -> dict:
        """Rename one plain marker (by name, or {index, tick, name} from list_markers when names repeat). One undo
        step; the same name again changes nothing."""
        args = {"action": "rename", "marker": _checked(markers.marker_ref, marker), "newName": _checked(markers.name, new_name, "new_name")}
        return _marker_write("playlist.marker", args, _timeline())

    @mcp.tool()
    def delete_marker(marker: str | dict) -> dict:
        """Delete one plain marker. Clips, other markers and the current loop range stay as they are. One undo
        step."""
        args = {"action": "delete", "marker": _checked(markers.marker_ref, marker)}
        return _marker_write("playlist.marker", args, _timeline())

    @mcp.tool()
    def set_loop(start_bar: int | None = None, end_bar: int | None = None, start_playback: bool = False,
                 start_tick: int | None = None, end_tick: int | None = None) -> dict:
        """Loop bars start_bar..end_bar, inclusive and 1-based: set_loop(5, 8) loops bars 5-8 and wraps just before
        bar 9. Or exact ticks [start_tick, end_tick). Switches to Song mode and turns the loop on. start_playback=False
        keeps playing or stopped as it is (the playhead moves to the loop's start only if it is outside the loop);
        True starts from the loop's start. Not an undo step (as the ruler)."""
        args = {"action": "set", **_checked(markers.bar_range, start_bar, end_bar, start_tick, end_tick), "startPlayback": bool(start_playback)}
        return _marker_write("playlist.loop", args, _timeline())

    @mcp.tool()
    def loop_section(marker: str | dict, end_marker: str | dict | None = None, start_playback: bool = False) -> dict:
        """Loop a section: from the named marker up to the next section marker (exclusive), or up to end_marker;
        the last section loops to the song's end. The bounds are fixed when set (renaming or deleting the marker later
        does not move the loop). Same playback rules as set_loop."""
        args: dict[str, Any] = {"action": "section", "marker": _checked(markers.marker_ref, marker), "startPlayback": bool(start_playback)}
        if end_marker is not None:
            args["endMarker"] = _checked(markers.marker_ref, end_marker, "end_marker")
        return _marker_write("playlist.loop", args, _timeline())

    @mcp.tool()
    def clear_loop() -> dict:
        """Clear the Playlist's loop range. Playback keeps going (or stays stopped) where it is; the whole song
        repeats again as normal. Nothing else changes; clearing twice is a no-op."""
        return _marker_write("playlist.loop", {"action": "clear"}, _timeline())

    @mcp.tool()
    def go_to_marker(marker: str | dict) -> dict:
        """Move the playhead to a marker (Song mode). Playing keeps playing from there; stopped stays stopped. A
        marker outside an active loop is refused (clear_loop or loop that section first)."""
        return _marker_write("transport.gotoMarker", {"marker": _checked(markers.marker_ref, marker)}, _timeline())

    @mcp.tool()
    def play_section(marker: str | dict | None = None, end_marker: str | dict | None = None,
                     start_bar: int | None = None, end_bar: int | None = None, wait: bool = False) -> dict:
        """Play a section once and stop at its end (exclusive): from the named marker to the next section (or
        end_marker), or bars start_bar..end_bar inclusive. The stop is LYNX's own, at the exact position (tempo changes
        included); the loop range is kept and works again afterwards. Stop, a seek or a loop edit ends it early.
        wait=True returns once it has stopped (bounded). Needs the "sectionPlayback" capability."""
        if "transport.playSection" not in _operations():
            raise LynxError("this LYNX SHARE cannot play a section once (no transport.playSection): it needs a "
                            "calvinw/LYNX-SHARE remote-api-ui build with \"sectionPlayback\"", "invalid")
        if (marker is None) == (start_bar is None and end_bar is None):
            raise LynxError("give marker (with an optional end_marker), or start_bar and end_bar", "invalid")
        if marker is not None:
            args: dict[str, Any] = {"marker": _checked(markers.marker_ref, marker)}
            if end_marker is not None:
                args["endMarker"] = _checked(markers.marker_ref, end_marker, "end_marker")
        else:
            if end_marker is not None:
                raise LynxError("end_marker goes with marker", "invalid")
            args = _checked(markers.bar_range, start_bar, end_bar)
        seen = _timeline()
        started = _marker_write("transport.playSection", args, seen)
        if not wait:
            return started
        audition = started["audition"]
        seconds = started["range"]["lengthTicks"] / seen["ppq"] * 60.0 / max(seen["bpm"], 1.0)
        deadline = time.monotonic() + seconds * 2 + 10.0
        while time.monotonic() < deadline:
            now = client.call("playlist.timeline")
            if not now["audition"]["active"] or now["audition"]["id"] != audition["id"]:
                return {**started, "audition": now["audition"], "playback": now["playback"]}
            time.sleep(0.1)
        raise LynxError("play_section: still playing after the expected time (is the audio device running?)", "failed")

    @mcp.tool()
    def select(pattern: Ref | None = None, channel: Ref | None = None, piano_roll: bool = False,
               mode: Literal["pattern", "song"] | None = None) -> dict:
        """Change what the user sees, not the music: make `pattern` the current pattern, select `channel` in the
        channel rack, and with piano_roll=True open the piano roll on them; mode switches pattern/song mode. Use it
        after writing notes so the user sees them. No undo step (except `mode`)."""
        if _extended():
            s = _session()
            args: dict[str, Any] = {}
            if pattern is not None:
                args["pattern"] = _pattern(s, pattern)["index"]
            if channel is not None:
                args["channel"] = _channel(s, channel)["index"]
            if piano_roll:
                args["pianoRoll"] = True
            if args:
                client.call("ui.select", args)
            _show(mode, None)
        else:
            if channel is not None or piano_roll:
                _need("ui.select", "select a channel or open the piano roll")
            _show(mode, pattern)
        return _transport(client.call("status"), "beats")

    # ---- the project file -----------------------------------------------------------------------------------
    @mcp.tool()
    def save_project(path: str | None = None) -> dict:
        """Save the project like File > Save: to its own file, or to `path` (a .lynx file; also for a project that
        has no file yet). Only when the user asks."""
        _need("project.save", "save")
        target = str(Path(path).expanduser().resolve()) if path else None
        return {"path": client.call("project.save", {"path": target}, write=True)["path"]}

    @mcp.tool()
    def new_project(path: str | None = None) -> dict:
        """Start a fresh default project (File > New), saved to `path` when given. Refused while the open project
        has unsaved changes, so nothing is lost: save first (only if the user wants that)."""
        _need("project.new", "start a new project")
        target = str(Path(path).expanduser().resolve()) if path else None
        r = client.call("project.new", {"path": target}, write=True)
        return {"path": r["path"] or None}

    # ---- undo and raw access --------------------------------------------------------------------------------
    @mcp.tool()
    def undo() -> dict:
        """Undo the last step (anyone's: this client's or the user's). Needs playback stopped."""
        r = client.write("history.undo")
        return {"changed": r["changed"], "can_undo": r["canUndo"], "can_redo": r["canRedo"]}

    @mcp.tool()
    def redo() -> dict:
        """Redo the last undone step. Needs playback stopped."""
        r = client.write("history.redo")
        return {"changed": r["changed"], "can_undo": r["canUndo"], "can_redo": r["canRedo"]}

    # ---- sounds ---------------------------------------------------------------------------------------------
    @mcp.tool()
    def find_sounds(query: str = "", kind: Literal["sample", "preset", "soundfont", "plugin"] | None = None,
                    limit: int = 25, everywhere: bool = False) -> dict:
        """Search the sounds LYNX can load onto a channel (its Browser library: FL Studio's Patches - drum and
        instrument samples, synth presets - LYNX's Presets, ~/Music, and every SoundFont preset LYNX indexed).

        query: words that must all appear in the sound's name or folder, case-insensitive; | separates
        alternatives inside a word ("kick", "e.piano|rhodes", "pad warm", "bass fingered|finger").
        kind: "sample" (audio file -> Sampler channel with load_sound, or an audio clip with place_sample), "preset" (FL synth preset -> LYNX's Synth, converted:
        an approximation of the FL plugin), "soundfont" (a General MIDI-style preset: pianos, strings, basses,
        and drum kits on bank 128 that play GM drum keys - 36 kick, 38 snare, 42 closed hat, 46 open hat),
        "plugin" (a hosted plugin preset: .lynxpreset saved with save_preset, or a Serum 2 Factory/User
        .SerumPreset - the real plugin with its whole state and wavetables included).
        everywhere: also Documents/Downloads/Desktop. Returns matches (pass "sound" to load_sound) and the folders
        with the most matches, to narrow the next search."""
        return library.search(query, kind, max(1, min(limit, 200)), everywhere)

    @mcp.tool()
    def load_sound(sound: str, channel: Ref | None = None, name: str | None = None) -> dict:
        """Give `channel` (id, name or index) the sound `sound` (an id from find_sounds: a file path, or a SoundFont
        preset "path.sf2#bank:program", or a plugin preset .lynxpreset; or "selected": the file highlighted in
        LYNX's Browser, see selected_sound), in place: its notes, mixer track, volume and pan stay. Without
        `channel`, a new channel. name: rename it. A .lynxpreset on a channel that already has that plugin only
        changes its sound. One undo step; works while playing with editsWhilePlaying (except a preset restored in
        place on a running plugin). Needs a LYNX build with channel.load_file (calvinw/LYNX-SHARE remote-api-ui)."""
        _need("channel.load_file", "load sounds")
        if sound.strip().lower() == "selected":
            picked = selected_sound()
            if not picked["selected"] or picked["kind"] in ("folder", "none", "other"):
                raise LynxError("nothing loadable is selected in LYNX's Browser (select a sample or preset file "
                                f"there first; selected: {picked['kind']})", "invalid")
            sound = picked["sound"]
        path, bank, program = library.parse_sound(sound)
        file_path = Path(path).expanduser()
        if file_path.suffix.lower() == ".serumpreset":
            file_path = serum_preset.to_lynxpreset(file_path)
        args: dict[str, Any] = {"path": str(file_path)}
        if bank is not None:
            args.update(bank=bank, program=program)
        s = _session()
        if channel is not None:
            args["channel"] = _channel(s, channel)["index"]
        if name:
            args["name"] = name
        r = client.write("channel.load_file", args, observed=s)
        return {"channel": r["channelId"], "index": r["channel"], "name": r["name"], "kind": r["kind"]}

    @mcp.tool()
    def selected_sound() -> dict:
        """What the user has highlighted in LYNX's Browser window: {"selected", "sound" (the path, usable with
        load_sound), "name", "kind": sample | soundfont | preset | plugin | folder | other | none}. Lets the user
        pick a sound by ear in the Browser and say "use this one". Needs a LYNX build with browser.selection
        (calvinw/LYNX-SHARE remote-api-ui)."""
        _need("browser.selection", "read the Browser's selection")
        r = client.call("browser.selection")
        return {"selected": r["selected"], "sound": r["path"], "name": r["name"], "kind": r["kind"]}

    @mcp.tool()
    def save_preset(channel: Ref, name: str | None = None, path: str | None = None) -> dict:
        """Save `channel`'s hosted plugin (e.g. Serum 2) with its whole current sound as a .lynxpreset. name: saved
        as <LYNX presets>/Plugins/<plugin>/<name>.lynxpreset (the plugin window's Presets menu and the Browser's
        "Plugin presets" list it; find_sounds kind="plugin" finds it). path: an absolute .lynxpreset path instead.
        Load it back with load_sound. Writes a file only (no undo step). Needs a LYNX build with
        channel.save_preset (calvinw/LYNX-SHARE remote-api-ui)."""
        _need("channel.save_preset", "save presets")
        if not name and not path:
            raise LynxError("give a name or a path", "invalid")
        s = _session()
        args: dict[str, Any] = {"channel": _channel(s, channel)["index"]}
        if name:
            args["name"] = name
        if path:
            args["path"] = str(Path(path).expanduser())
        r = client.write("channel.save_preset", args, observed=s)
        return {"path": r["path"], "channel": _channel(s, channel)["channelId"]}

    @mcp.tool()
    def remote_call(op: str, args: dict | None = None) -> dict:
        """Call any Remote Control operation directly (api.describe lists them; see LYNX SHARE's
        docs/REMOTE_CONTROL.md), e.g. effect.catalog, effect.load, playlist.edit, instrument.replace. The project
        guard (expectedProjectId/Epoch/Revision) is filled in from a fresh status for edits. Raw units: ticks,
        indices, normalized values."""
        read_only = {"api.describe", "status", "changes", "session.inspect", "device.state", "pattern.notes",
                     "plugin.inspect", "effect.catalog", "instrument.catalog", "playlist.inspect", "transport.stop",
                     "browser.selection", "playlist.timeline"}
        if op == "project.read" or op == "project.edit":
            raise LynxError("use the other tools; whole-document reads and edits are not exposed raw", "invalid")
        return client.call(op, args) if op in read_only else client.write(op, args)

    return mcp


def main() -> None:
    build_app().run()


if __name__ == "__main__":
    main()
