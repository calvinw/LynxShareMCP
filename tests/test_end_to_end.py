"""End to end: an MCP client calls this server over stdio, which drives a real LYNX SHARE (with its window) through
its Remote Control API, in a throwaway settings profile. Skipped unless LYNX_BIN names the app's binary.

    LYNX_BIN=../LYNX-SHARE/build/LYNX_artefacts/Release/LYNX.app/Contents/MacOS/LYNX .venv/bin/pytest -v   # macOS
    LYNX_BIN=../LYNX-SHARE/build/LYNX_artefacts/Release/LYNX .venv/bin/pytest -v                           # Linux
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

BIN = os.path.expanduser(os.environ.get("LYNX_BIN", ""))
pytestmark = pytest.mark.skipif(not BIN, reason="set LYNX_BIN to run against LYNX SHARE")


@pytest.fixture(scope="module")
def lynx_profile(tmp_path_factory):
    """LYNX SHARE running with Remote Control on, its settings and discovery record in a temporary profile."""
    profile = tmp_path_factory.mktemp("profile")
    # the plugins this user's LYNX already scanned (Serum 2), so the test profile needs no scan of its own
    real = Path.home() / ("Library/Application Support/LYNX" if sys.platform == "darwin" else ".config/LYNX")
    (profile / "LYNX").mkdir()
    for name in ("plugins.xml", "plugin-folders.txt"):
        if (real / name).is_file():
            shutil.copy(real / name, profile / "LYNX" / name)
    env = {**os.environ, "LYNX_PROFILE_DIR": str(profile), "LYNX_CONTROL_ENABLED": "1"}
    proc = subprocess.Popen([BIN], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    record = Path(profile) / "LYNX/control/connection.json"
    deadline = time.time() + 60
    while time.time() < deadline and not record.exists():
        time.sleep(0.25)
    if not record.exists():
        proc.kill()
        pytest.fail("LYNX SHARE did not publish its Remote Control record")
    yield str(profile)
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()


def run_session(profile: str, body):
    params = StdioServerParameters(command=sys.executable, args=["-m", "lynx_share_mcp"],
                                   env={**os.environ, "LYNX_PROFILE_DIR": profile})

    async def main():
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()

            async def call(tool, /, **args):
                res = await session.call_tool(tool, args)
                text = res.content[0].text if res.content else "null"
                if res.is_error:
                    raise RuntimeError(f"{tool}: {text}")
                return json.loads(text)

            await body(call)

    anyio.run(main)


def test_build_a_beat_and_play_it(lynx_profile):
    async def body(call):
        status = await call("lynx_status")
        assert status["app_version"]
        assert (await call("lynx_launch"))["already"] is True

        await call("set_tempo", bpm=96)
        ch = (await call("add_channel", name="Bass", instrument="Synth"))["channel"]
        pat = (await call("add_pattern", name="Groove"))["pattern"]
        notes = [{"position": i, "length": 0.5, "key": k} for i, k in enumerate([36, 36, 43, 41])]
        assert (await call("write_notes", pattern=pat, channel=ch, notes=notes))["written"] == 4
        # by name, adding
        await call("write_notes", pattern="Groove", channel="Bass", replace=False,
                   notes=[{"position": 3.5, "length": 0.5, "key": 48, "velocity": 0.5}])

        got = await call("get_notes", pattern=pat, format="full")
        assert [(n["position"], n["length"], n["key"]) for n in got["notes"]] == \
            [(0, 0.5, 36), (1, 0.5, 36), (2, 0.5, 43), (3, 0.5, 41), (3.5, 0.5, 48)]

        clip = (await call("place_pattern", pattern=pat, position=0, track=1))["clip"]
        state = await call("get_project_state", detail="full")
        assert state["bpm"] == 96
        assert any(c["clipId"] == clip and c["track"] == 1 for c in state["clips"])
        assert any(c["channelId"] == ch and c["name"] == "Bass" for c in state["channels"])

        # the default reads are compact: the summary's form and track runs, notes without default fields
        summary = await call("get_project_state")
        assert summary["meter"] == "4/4" and summary["bpm"] == 96
        assert any(p["name"] == "Groove" and p["notes"] == 5 and p["beats"] >= 4 for p in summary["patterns"])
        assert any(t["index"] == 1 and t["clips"] == {"Groove": ["1"]} for t in summary["tracks"]), summary["tracks"]
        assert summary["form"][0] == {"bars": "1", "parts": ["Groove"]}, summary["form"]
        compact = await call("get_notes", pattern=pat)
        assert compact["channel"] is not None and "velocity" not in compact["notes"][0]
        assert [(n["position"], n["note"]) for n in compact["notes"]][:3] == [(0, "C2"), (1, "C2"), (2, "G2")]
        assert compact["notes"][-1]["velocity"] == 0.5
        # note names round-trip through write_notes
        await call("write_notes", pattern=pat, channel=ch, replace=False, notes=[{"position": 2.5, "note": "Bb2"}])
        assert any(n["key"] == 46 for n in (await call("get_notes", pattern=pat))["notes"])
        await call("undo")

        await call("set_channel", channel=ch, name="Sub", volume=0.5, pan=-0.25)
        state = await call("get_project_state", detail="full")
        sub = next(c for c in state["channels"] if c["channelId"] == ch)
        assert (sub["name"], round(sub["volume"], 3), round(sub["pan"], 3)) == ("Sub", 0.5, -0.25)

        await call("rename_pattern", pattern=pat, name="Verse")
        shown = await call("select", pattern="Verse", mode="pattern")
        assert shown["mode"] == "pattern"

        t = await call("play")
        assert t["state"] == "playing", t
        time.sleep(0.5)
        t = await call("transport_status")
        assert t["state"] == "playing" and t["position"] > 0, t
        if not (await call("remote_call", op="status"))["capabilities"].get("editsWhilePlaying"):
            with pytest.raises(RuntimeError, match="(?i)stop"):
                await call("set_tempo", bpm=100)
        assert (await call("stop"))["state"] == "stopped"

        await call("undo")  # the rename
        state = await call("get_project_state", detail="full")
        assert any(p["patternId"] == pat and p["name"] == "Groove" for p in state["patterns"])
        await call("redo")

        await call("delete_clip", clip=clip)
        await call("delete_pattern", pattern=pat)
        await call("delete_channel", channel=ch)
        state = await call("get_project_state", detail="full")
        assert not any(p["patternId"] == pat for p in state["patterns"])
        assert not any(c["channelId"] == ch for c in state["channels"])

    run_session(lynx_profile, body)


@pytest.mark.skipif(sys.platform != "darwin", reason="Serum 2 is installed on the Mac only")
def test_serum_parameters(lynx_profile):
    async def body(call):
        found = await call("list_instruments", query="Serum")
        assert any(i["name"] == "Serum 2" for i in found["instruments"])
        ch = (await call("add_channel", instrument="Serum 2", name="Serum"))["channel"]

        filt = await call("plugin_params", channel=ch, search="filter 1")
        names = {p["name"]: p for p in filt["parameters"]}
        assert {"Filter 1 On", "Filter 1 Type", "Filter 1 Freq"} <= set(names)
        assert names["Filter 1 Type"].get("steps", 0) > 2  # the VST3 reports its menu's steps
        assert (await call("plugin_params", channel=ch, search="macro"))["matched"] >= 8

        r = await call("set_plugin_params", channel=ch,
                       values={"Filter 1 On": 1, "Filter 1 Freq": 0.3, "Filter 1 Type": 0.1, "Macro 1": 0.7})
        got = {p["name"]: p for p in r["changed"]}
        assert got["Filter 1 On"]["display"] == "On"
        assert got["Macro 1"]["value"] == pytest.approx(0.7, abs=1e-4)
        steps = names["Filter 1 Type"]["steps"]
        assert got["Filter 1 Type"]["value"] == pytest.approx(round(0.1 * (steps - 1)) / (steps - 1), abs=1e-4)

        await call("undo")
        after = await call("plugin_params", channel=ch, search="macro 1")
        assert after["parameters"][0]["value"] == pytest.approx(0, abs=1e-4)

        if (await call("remote_call", op="status"))["capabilities"].get("editsWhilePlaying"):
            await call("play", mode="song", from_position=0)  # knobs turn live on the running plugin
            r = await call("set_plugin_params", channel=ch, values={"Macro 2": 0.55})
            assert r["changed"][0]["value"] == pytest.approx(0.55, abs=1e-3), r
            assert (await call("transport_status"))["state"] == "playing"
            await call("stop")

    run_session(lynx_profile, body)


def test_errors(lynx_profile):
    async def body(call):
        with pytest.raises(RuntimeError, match="pattern"):
            await call("get_notes", pattern="No Such Pattern")
        with pytest.raises(RuntimeError, match="channel"):
            await call("write_notes", pattern=0, notes=[{"position": 0, "key": 60}])
        with pytest.raises(RuntimeError, match="unknown instrument"):
            await call("add_channel", instrument="No Such Synth")
        with pytest.raises(RuntimeError, match="native|hosted"):
            await call("plugin_params", channel=0)  # the demo's Kick is a built-in instrument

    run_session(lynx_profile, body)


def test_ui_hooks_save_pause_select(lynx_profile, tmp_path):
    """The remote-api-ui additions: ui.select, transport.pause, play from a position, project.save, project.new."""
    missing = []  # pytest.skip inside the anyio task group would lose its reason, so skip after the session

    async def body(call):
        try:
            await call("pause")
        except RuntimeError as e:
            if "cannot pause" in str(e):
                missing.append(True)
                return
            raise

        ch = (await call("add_channel", name="Keys", instrument="Synth"))["channel"]
        pat = (await call("add_pattern", name="Chords", bars=2))["pattern"]
        await call("write_notes", pattern=pat, channel=ch, notes=[{"position": 0, "length": 4, "key": k}
                                                                    for k in (60, 64, 67)])
        await call("add_pattern", name="Other")  # becomes current
        status = await call("lynx_status")
        shown = await call("select", pattern=pat, channel=ch, piano_roll=True)
        state = await call("get_project_state", detail="full")
        assert state["currentPattern"] == next(p["index"] for p in state["patterns"] if p["patternId"] == pat)
        assert (await call("lynx_status"))["can_undo"] == status["can_undo"]  # select is not an edit

        t = await call("play", mode="pattern", pattern=pat, from_position=4)
        assert t["state"] == "playing" and t["mode"] == "pattern", t
        assert 4 <= t["position"] < 6, t  # the position after the jump, not the one before it
        time.sleep(0.4)
        paused = await call("pause")
        assert paused["state"] == "stopped" and paused["position"] >= 4, paused
        time.sleep(0.3)
        assert (await call("transport_status"))["position"] == pytest.approx(paused["position"], abs=0.01)
        await call("stop")

        saved = await call("save_project", path=str(tmp_path / "ui.lynx"))
        assert os.path.getsize(saved["path"]) > 0
        assert (await call("save_project"))["path"] == saved["path"]  # its own file now

        await call("set_tempo", bpm=101)
        with pytest.raises(RuntimeError, match="unsaved"):
            await call("new_project")
        await call("save_project")
        fresh = await call("new_project")
        state = await call("get_project_state", detail="full")
        assert not any(p["patternId"] == pat for p in state["patterns"]), fresh

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build has no remote-api-ui additions (stock release)")


def test_notes_while_playing(lynx_profile):
    """remote-api-ui: write_notes / clear_notes go through while the transport runs (the notesWhilePlaying
    capability); other edits are still refused until stop."""
    missing = []

    async def body(call):
        caps = (await call("remote_call", op="status"))["capabilities"]
        if not caps.get("notesWhilePlaying"):
            missing.append(True)
            return
        ch = (await call("add_channel", name="Lead", instrument="Synth"))["channel"]
        pat = (await call("add_pattern", name="Loop", bars=1))["pattern"]
        await call("write_notes", pattern=pat, channel=ch, notes=[{"position": 0, "length": 1, "key": 60}])
        assert (await call("play", mode="pattern", pattern=pat))["state"] == "playing"
        time.sleep(0.3)
        r = await call("write_notes", pattern=pat, channel=ch,
                       notes=[{"position": b, "length": 0.5, "key": 60 + 2 * b} for b in range(4)])
        assert r["total_notes"] == 4, r
        assert (await call("transport_status"))["state"] == "playing"  # the loop kept running
        assert [n["key"] for n in (await call("get_notes", pattern=pat, format="full"))["notes"]] == [60, 62, 64, 66]
        assert (await call("clear_notes", pattern=pat))["remaining"] == 0
        if not caps.get("editsWhilePlaying"):
            with pytest.raises(RuntimeError, match="(?i)stop"):
                await call("rename_pattern", pattern=pat, name="Busy")  # not a note edit: still needs a stop
        await call("stop")
        await call("undo")  # the clear is one undo step
        assert len((await call("get_notes", pattern=pat, format="full"))["notes"]) == 4

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build cannot edit notes while playing (no notesWhilePlaying capability)")


def test_edits_while_playing(lynx_profile):
    """remote-api-ui editsWhilePlaying: channels, patterns, clips, renames, project edits, plugin knobs and undo
    all go through while the song keeps playing."""
    missing = []

    async def body(call):
        caps = (await call("remote_call", op="status"))["capabilities"]
        if not caps.get("editsWhilePlaying"):
            missing.append(True)
            return
        ch = (await call("add_channel", name="WP Keys", instrument="Synth"))["channel"]
        pat = (await call("add_pattern", name="A", bars=1))["pattern"]
        await call("write_notes", pattern=pat, channel=ch, notes=[{"position": 0, "length": 1, "key": 60}])
        await call("place_pattern", pattern=pat, track=0, position=0)
        await call("play", mode="song", from_position=0)
        time.sleep(0.3)
        ch2 = (await call("add_channel", name="WP Bass", instrument="Synth"))["channel"]
        pat2 = (await call("add_pattern", name="B", bars=1))["pattern"]
        await call("write_notes", pattern=pat2, channel=ch2, notes=[{"position": 0, "length": 2, "key": 36}])
        await call("place_pattern", pattern=pat2, track=1, position=4)
        await call("rename_pattern", pattern=pat, name="A2")  # a project.edit
        await call("set_tempo", bpm=128)
        assert (await call("transport_status"))["state"] == "playing"
        state = await call("get_project_state", detail="full")
        assert {p["name"] for p in state["patterns"]} >= {"A2", "B"}, state["patterns"]
        await call("undo")  # the tempo change, while playing
        assert (await call("transport_status"))["bpm"] != 128
        assert (await call("transport_status"))["state"] == "playing"
        await call("stop")

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build cannot edit while playing (no editsWhilePlaying capability)")


def test_place_sample(lynx_profile, tmp_path):
    """remote-api-ui playlist.add_audio: a sample becomes an audio clip (not a note), its own length at the tempo;
    reuse plays a second drop through the same channel; works while playing."""
    import math
    import struct
    import wave

    wav = tmp_path / "Hit.wav"
    with wave.open(str(wav), "wb") as w:  # one second of a 440 Hz tone
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 44100)))
                               for i in range(44100)))
    missing = []

    async def body(call):
        ops = (await call("remote_call", op="api.describe"))["operations"]
        if "playlist.add_audio" not in ops:
            missing.append(True)
            return
        await call("set_tempo", bpm=120)
        r = await call("place_sample", sound=str(wav), position=8, track=3)
        clip = r["clips"][0]
        assert clip["kind"] == "audio" and clip["track"] == 3 and clip["channel"] == "Hit", r
        assert abs(clip["position"] - 8) < 1e-6 and abs(clip["length"] - 2) < 0.01, r  # 1 s at 120 BPM = 2 beats
        await call("play", mode="song", from_position=0)
        r2 = await call("place_sample", sound=str(wav), position=16, track=3)  # reuse: the same channel
        assert r2["clips"][0]["kind"] == "audio"
        assert (await call("transport_status"))["state"] == "playing"
        await call("stop")
        state = await call("get_project_state")
        assert len([c for c in state["channels"] if "Hit" in str(c)]) == 1, state["channels"]
        assert "audio: Hit" in json.dumps(state), state
        with pytest.raises(RuntimeError, match="(?i)no sample is selected|nothing"):
            await call("place_sample")  # a fresh window has nothing selected in the Browser
        if "pattern.delete" in ops:  # the Pattern menu's Delete, while playing, with its clips
            ch = (await call("add_channel", name="Del Synth", instrument="Synth"))["channel"]
            pat = (await call("add_pattern", name="Doomed", bars=1))["pattern"]
            await call("write_notes", pattern=pat, channel=ch, notes=[{"position": 0, "length": 1, "key": 60}])
            await call("place_pattern", pattern=pat, track=6, position=0)
            await call("play", mode="song", from_position=0)
            assert (await call("delete_pattern", pattern="Doomed"))["name"] == "Doomed"
            assert "Doomed" not in json.dumps(await call("get_project_state"))
            await call("stop")
            await call("undo")
            assert "Doomed" in json.dumps(await call("get_project_state"))
        if "channel.delete" in ops:  # the rack's own Delete: also in projects with arrangements, also playing
            await call("play", mode="song", from_position=0)
            r = await call("delete_channel", channel="Hit")
            assert r["name"] == "Hit"
            state = await call("get_project_state")
            assert "Hit" not in json.dumps(state), state  # the channel and both audio clips went
            await call("stop")
            await call("undo")
            assert "audio: Hit" in json.dumps(await call("get_project_state"))

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build has no playlist.add_audio (stock release)")


@pytest.mark.skipif(sys.platform != "darwin", reason="Serum 2 is installed on the Mac only")
def test_serum_factory_preset(lynx_profile):
    """remote-api-ui: find_sounds lists Serum 2's own .SerumPreset library, and load_sound converts one into a
    Serum 2 channel."""
    missing = []

    async def body(call):
        ops = (await call("remote_call", op="api.describe"))["operations"]
        found = await call("find_sounds", query="serum 2 factory", kind="plugin", limit=5)
        serum = [r for r in found["results"] if r["sound"].endswith(".SerumPreset")]
        if "channel.load_file" not in ops or not serum:
            missing.append(True)
            return
        r = await call("load_sound", sound=serum[0]["sound"], name="Factory")
        assert r["kind"] in ("plugin", "lynxpreset"), r
        state = await call("get_project_state", detail="full")
        ch = next(c for c in state["channels"] if c["name"] == "Factory")
        assert "Serum 2" in json.dumps(ch), ch

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("no channel.load_file (stock release) or no Serum 2 presets installed")


def test_browser_selection(lynx_profile):
    """remote-api-ui: selected_sound reports the Browser's selection (nothing is selected in a fresh window), and
    load_sound("selected") refuses cleanly when nothing loadable is selected."""
    missing = []

    async def body(call):
        try:
            picked = await call("selected_sound")
        except RuntimeError as e:
            if "browser.selection" in str(e):
                missing.append(True)
                return
            raise
        assert set(picked) == {"selected", "sound", "name", "kind"}, picked
        assert picked["kind"] in {"sample", "soundfont", "preset", "plugin", "folder", "other", "none"}
        if picked["kind"] in ("folder", "other", "none"):
            with pytest.raises(RuntimeError, match="nothing loadable"):
                await call("load_sound", sound="selected")

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build has no browser.selection (stock release)")


def test_track_switches(lynx_profile):
    """remote-api-ui: set_track mutes / solos / renames playlist tracks, also while playing; channel mute while
    playing (levelsWhilePlaying)."""
    missing = []

    async def body(call):
        caps = (await call("remote_call", op="status"))["capabilities"]
        if not caps.get("tracksWhilePlaying"):
            missing.append(True)
            return
        ch = (await call("add_channel", name="Tone", instrument="Synth"))["channel"]
        pat = (await call("add_pattern", name="T", bars=1))["pattern"]
        await call("write_notes", pattern=pat, channel=ch, notes=[{"position": 0, "length": 1, "key": 60}])
        for t in (0, 1, 2):
            await call("place_pattern", pattern=pat, track=t, position=0)
        await call("set_track", track=1, muted=True, name="Alt")
        tracks = {t["index"]: t for t in (await call("get_project_state", detail="full"))["tracks"]}
        assert tracks[1]["muted"] and tracks[1]["name"] == "Alt" and not tracks[0]["muted"]
        await call("play", mode="song", from_position=0)
        r = await call("set_track", track=2, solo=True)
        assert r["while_playing"], r
        tracks = {t["index"]: t for t in (await call("get_project_state", detail="full"))["tracks"]}
        assert tracks[0]["muted"] and tracks[1]["muted"] and not tracks[2]["muted"]
        await call("set_channel", channel=ch, muted=True)  # levels while playing
        assert (await call("transport_status"))["state"] == "playing"
        await call("set_track", track=[0], solo=False)
        tracks = {t["index"]: t for t in (await call("get_project_state", detail="full"))["tracks"]}
        assert not any(tracks[i]["muted"] for i in (0, 1, 2))
        await call("stop")

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build cannot switch playlist tracks (no tracksWhilePlaying capability)")


def test_variations_and_effects(lynx_profile):
    """clone_pattern, replace_instrument, and effects on mixer tracks: list, add, read, set, remove."""
    async def body(call):
        ch = (await call("add_channel", instrument="Synth", name="Keys"))["channel"]
        pat = (await call("add_pattern", name="Keys A"))["pattern"]
        await call("write_notes", pattern=pat, channel=ch, notes=[{"position": 0, "length": 1, "note": "C4"},
                                                                   {"position": 1, "length": 1, "note": "E4"}])
        b = await call("clone_pattern", pattern="Keys A", name="Keys B")
        assert b["name"] == "Keys B" and b["copied_from"] == "Keys A"
        assert [n["note"] for n in (await call("get_notes", pattern="Keys B"))["notes"]] == ["C4", "E4"]

        r = await call("replace_instrument", channel="Keys", instrument="3x Osc")
        assert r["channel"] == ch and r["instrument"] == "3x Osc"
        assert len((await call("get_notes", pattern="Keys A"))["notes"]) == 2  # the notes stay

        names = {e["name"] for e in (await call("list_effects"))["effects"]}
        assert {"Reeverb 2", "Fruity Limiter"} <= names
        mix = next(c["mixer"] for c in (await call("get_project_state", detail="full"))["channels"] if c["channelId"] == ch)
        added = await call("add_effect", mixer_track=mix, effect="Reeverb 2")
        slot = added["slot"]
        fx = (await call("get_effects", mixer_track=mix))["mixer_tracks"]
        assert fx and any(e["slot"] == slot and e["name"] == "Reeverb 2" for e in fx[0]["effects"]), fx
        params = (await call("plugin_params", mixer_track=mix, slot=slot))["parameters"]
        assert params
        p = next(q for q in params if not q.get("read_only") and "steps" not in q)
        changed = await call("set_plugin_params", mixer_track=mix, slot=slot, values={p["name"]: 0.25})
        assert abs(changed["changed"][0]["value"] - 0.25) < 0.02, changed
        await call("remove_effect", mixer_track=mix, slot=slot)
        assert not (await call("get_effects", mixer_track=mix))["mixer_tracks"]

        with pytest.raises(RuntimeError, match="unknown effect"):
            await call("add_effect", mixer_track=mix, effect="No Such Effect")
        with pytest.raises(RuntimeError, match="either channel"):
            await call("plugin_params", channel=ch, mixer_track=mix, slot=0)

    run_session(lynx_profile, body)


def test_analyze_and_check_bass(lynx_profile):
    """analyze_pattern names chords and numerals; check_bass finds the bass note that clashes."""
    async def body(call):
        keys = (await call("add_channel", instrument="Synth", name="Pad"))["channel"]
        bass = (await call("add_channel", instrument="Synth", name="Low"))["channel"]
        chords = [("C4 E4 G4", 0), ("A3 C4 E4", 4), ("F3 A3 C4", 8), ("G3 B3 D4 F4", 12)]  # I vi IV V7 in C
        await call("add_pattern", name="Prog")
        await call("write_notes", pattern="Prog", channel=keys, notes=[
            {"position": at, "length": 4, "note": n} for names, at in chords for n in names.split()])
        r = await call("analyze_pattern", pattern="Prog")
        assert r["key"] == "C major" and r["romans"] == "I - vi - IV - V7", r
        assert r["chords"][3]["at"] == "4:1" and r["chords"][3]["chord"] == "G7"

        await call("add_pattern", name="Low line")
        line = [("C2", 0, 4), ("A1", 4, 3), ("B1", 7, 1), ("F2", 8, 4), ("C#2", 12, 4)]  # B1 passes; C#2 clashes
        await call("write_notes", pattern="Low line", channel=bass,
                   notes=[{"position": at, "length": ln, "note": n} for n, at, ln in line])
        chk = await call("check_bass", bass_pattern="Low line", chords_pattern="Prog")
        assert chk["chord_tones"] == {"root": 3}, chk
        verdicts = {f["note"]: f["verdict"] for f in chk["outside_the_chord"]}
        assert verdicts["B1"].startswith("passing") and verdicts["C#2"].startswith("clash"), verdicts
        assert chk["ok"] is False
        assert "single_line" in await call("analyze_pattern", pattern="Low line")

    run_session(lynx_profile, body)


def test_mixer_routing(lynx_profile):
    """remote-api-ui: set_mixer_track renames, route_mixer adds a send / bus / sidechain (also while playing),
    refuses a loop and removes routes; get_mixer reads it all back."""
    missing = []

    async def body(call):
        caps = (await call("remote_call", op="status"))["capabilities"]
        if not caps.get("mixerRouting"):
            missing.append(True)
            return
        a = (await call("add_channel", name="Lead", instrument="Synth"))["channel"]
        b = (await call("add_channel", name="Pad2", instrument="Synth"))["channel"]
        chans = {c["name"]: c for c in (await call("get_project_state"))["channels"]}
        ma, mb = chans["Lead"]["mixer"], chans["Pad2"]["mixer"]
        await call("add_channel", name="BusFeed", instrument="Synth")  # a mixer track of its own, used as the bus
        bus = {c["name"]: c for c in (await call("get_project_state"))["channels"]}["BusFeed"]["mixer"]
        assert bus not in (0, ma, mb)
        assert (await call("set_mixer_track", track=bus, name="Verb bus"))["name"] == "Verb bus"

        r = await call("route_mixer", from_track=ma, to_track=bus, level=0.5)
        assert r["sends"] == [{"to": bus, "level": 0.5, "pre": False, "sidechainOnly": False}] and r["toMaster"], r
        r = await call("route_mixer", from_track=ma, to_track=bus, pre=True)  # keeps its level
        assert r["sends"][0]["level"] == 0.5 and r["sends"][0]["pre"], r
        with pytest.raises(RuntimeError, match="loop"):
            await call("route_mixer", from_track=bus, to_track=ma)

        await call("play", mode="song", from_position=0)
        r = await call("route_mixer", from_track=mb, to_track=bus, only=True)  # a bus, off the Master
        assert not r["toMaster"] and [s["to"] for s in r["sends"]] == [bus], r
        assert (await call("transport_status"))["state"] == "playing"
        await call("stop")

        r = await call("route_mixer", from_track=ma, to_track=mb, sidechain=True)
        assert any(s["to"] == mb and s["sidechainOnly"] for s in r["sends"]), r

        mixer = {t["index"]: t for t in (await call("get_mixer"))["tracks"]}
        assert mixer[bus]["name"] == "Verb bus" and a is not None and b is not None
        assert mixer[mb]["channels"] and bus in [s["to"] for s in mixer[mb]["sends"]]

        r = await call("route_mixer", from_track=ma, to_track=bus, enabled=False)
        assert bus not in [s["to"] for s in r["sends"]], r
        assert (await call("set_mixer_track", track=bus, name=""))["name"] == f"Insert {bus}"

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build cannot route mixer tracks (no mixerRouting capability)")


def test_listen(lynx_profile):
    """remote-api-ui "listen": the next pass(es) of the playing loop, the next seconds and the Audio logger's history
    to a float WAV while playback goes on; refusals; no project change. A stock build says what it needs."""
    from lynx_share_mcp import listening

    missing = []

    async def body(call):
        caps = (await call("remote_call", op="status"))["capabilities"]
        if not caps.get("listen"):
            with pytest.raises(RuntimeError, match="remote-api-ui"):
                await call("listen")
            missing.append(True)
            return
        await call("set_tempo", bpm=130)
        ch = (await call("add_channel", name="Listen", instrument="Synth"))["channel"]
        pat = (await call("add_pattern", name="OneBar"))["pattern"]
        await call("write_notes", pattern=pat, channel=ch,
                   notes=[{"position": i, "length": 0.5, "key": k} for i, k in enumerate([57, 60, 64, 67])])
        await call("play", mode="pattern", pattern=pat)
        before = (await call("remote_call", op="status"))["revision"]

        one = await call("listen")
        assert one["state"] == "ready" and one["mode"] == "loops" and one["loopKind"] == "pattern", one
        rate = one["sampleRate"]
        bar = 4 * 60 / 130 * rate  # 1.846 s at 130 BPM, a sanity check only (the engine places the passes)
        assert abs(one["frames"] - bar) <= 2, (one["frames"], bar)
        assert one["passes"] == 1 and one["wrapOffsets"] == [] and one["tap"] == "masterPostFader"
        channels, wav_rate, samples = listening.float_frames(one["path"])
        assert (channels, wav_rate, len(samples) // 2) == (2, rate, one["frames"])
        assert not one["silent"] and max(abs(v) for v in samples) > 1e-3

        two = await call("listen", loops=2, pcm16=True)
        assert two["passes"] == 2 and len(two["wrapOffsets"]) == 1
        assert abs(two["wrapOffsets"][0] - bar) <= 2 and abs(two["frames"] - 2 * bar) <= 3, two
        assert Path(two["pcm16Path"]).is_file()

        timed = await call("listen", seconds=1.5)
        assert timed["mode"] == "seconds" and timed["frames"] == round(1.5 * rate), timed

        # seconds over several passes of the pattern: Pattern mode never wraps the transport, so the pass starts are
        # the pattern's repetitions; the same Master latency as the loops captures, and no alignment of the start
        five = await call("listen", seconds=5)
        assert five["frames"] == 5 * rate and five["loopKind"] == "pattern", five
        assert five["loopWraps"] == len(five["wrapOffsets"]) and five["loopWraps"] in (2, 3), five
        joins = five["wrapOffsets"]
        assert all(abs(b - a - bar) <= 2 for a, b in zip(joins, joins[1:])), joins
        assert five["latencySamples"] == one["latencySamples"] == two["latencySamples"], (five, one)
        assert five["alignmentSamples"] == 0 and one["alignmentSamples"] == one["latencySamples"], (five, one)
        # this LYNX runs in a disposable profile: its files stay in the profile (never the shared listen folder)
        for r in (one, two, timed, five):
            assert Path(r["path"]).resolve().is_relative_to(Path(lynx_profile).resolve() / "cache" / "LYNX listen"), r["path"]

        assert (await call("transport_status"))["state"] == "playing"  # playback went on throughout
        try:  # (the Audio logger's state is the app's default in this profile; listen never changes it)
            hist = await call("listen", last_seconds=2)
            assert hist["mode"] == "last_seconds" and hist["tap"].startswith("master") and hist["frames"] > 0, hist
        except RuntimeError as e:
            assert "audio logger" in str(e).lower(), e
        for bad in ({"loops": 1.5}, {"loops": 9}, {"seconds": 0}, {"seconds": 1, "loops": 1}, {"last_seconds": 500}):
            with pytest.raises(RuntimeError):
                await call("listen", **bad)
        assert (await call("remote_call", op="status"))["revision"] == before  # no edit, no undo step

        await call("stop")
        with pytest.raises(RuntimeError, match="(?i)stopped"):
            await call("listen")
        assert (await call("listen", seconds=0.5))["frames"] == round(0.5 * rate)  # (stopped: still the Master)

        await call("delete_pattern", pattern=pat)
        await call("delete_channel", channel=ch)

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX build cannot listen (no listen capability)")


def test_playlist_markers(lynx_profile):
    """remote-api-ui "playlistMarkers" / "sectionPlayback": markers as sections, bar loops, seek, play a section once;
    listen follows the loop. A stock build says what it needs."""
    missing = []

    async def body(call):
        caps = (await call("remote_call", op="status"))["capabilities"]
        if not caps.get("playlistMarkers"):
            with pytest.raises(RuntimeError, match="remote-api-ui"):
                await call("list_markers")
            missing.append(True)
            return
        await call("stop")
        await call("set_tempo", bpm=90)
        ch = (await call("add_channel", name="Markers", instrument="Synth"))["channel"]
        pat = (await call("add_pattern", name="SixteenBars", bars=16))["pattern"]
        await call("write_notes", pattern=pat, channel=ch, notes=[{"position": 4 * b, "length": 1, "key": 60} for b in range(16)])
        await call("place_pattern", pattern=pat, position=0, track=7)

        before = (await call("remote_call", op="status"))["revision"]
        for name, bar in (("Intro", 1), ("Verse", 5), ("Hook", 9)):
            added = await call("add_marker", name=name, bar=bar)
            assert added["marker"]["bar"] == bar and added["marker"]["tick"] == (bar - 1) * 3840, added
        assert (await call("remote_call", op="status"))["revision"] == before + 3
        t = await call("list_markers")
        sec = {s["name"]: s for s in t["sections"]}
        assert (sec["Verse"]["startTicks"], sec["Verse"]["endTicks"], sec["Verse"]["startBar"], sec["Verse"]["endBar"]) == (15360, 30720, 5, 8)
        assert sec["Hook"]["endTicks"] == t["songEnd"]["tick"] >= 61440
        with pytest.raises(RuntimeError, match="already"):
            await call("add_marker", name="verse", bar=3)
        with pytest.raises(RuntimeError, match="bar"):
            await call("add_marker", name="Odd", bar=2.5)

        # one undo step per marker edit
        await call("undo")
        assert "Hook" not in {s["name"] for s in (await call("list_markers"))["sections"]}
        await call("redo")
        assert "Hook" in {s["name"] for s in (await call("list_markers"))["sections"]}

        # loop the Verse by bars, play, listen to one pass: the engine wraps at bar 9
        loop = await call("set_loop", start_bar=5, end_bar=8)
        assert loop["loop"]["startTicks"] == 15360 and loop["loop"]["endTicks"] == 30720, loop
        assert (await call("loop_section", marker="verse"))["changed"] is False  # (the same range)
        await call("play", mode="song")
        t = await call("list_markers")
        assert t["playback"]["kind"] == "loopRegion" and t["playback"]["playing"], t["playback"]
        one = await call("listen")
        rate = one["sampleRate"]
        assert one["loopKind"] == "loopRegion" and abs(one["frames"] - 16 * 60 / 90 * rate) <= 2, one
        with pytest.raises(RuntimeError, match="outside the loop"):
            await call("go_to_marker", marker="Hook")

        # clear while playing: keeps playing; then seek to the Hook
        cleared = await call("clear_loop")
        assert cleared["changed"] and cleared["playback"]["playing"], cleared
        assert (await call("clear_loop"))["changed"] is False
        went = await call("go_to_marker", marker="Hook")
        assert went["positionTicks"] == 30720 and went["playing"], went
        await call("stop")

        # play the Intro once: it stops exactly at bar 5
        done = await call("play_section", marker="Intro", wait=True)
        assert done["audition"]["ended"] == "reachedEnd", done
        status = await call("remote_call", op="status")
        assert not status["playing"] and status["positionTicks"] == 15360, status

        # rename and delete by the identity list_markers gives
        await call("rename_marker", marker="Hook", new_name="Chorus")
        chorus = next(m for m in (await call("list_markers"))["markers"] if m["name"] == "Chorus")
        await call("delete_marker", marker=chorus)
        names = [m["name"] for m in (await call("list_markers"))["markers"]]
        assert "Chorus" not in names and "Verse" in names

    run_session(lynx_profile, body)
    if missing:
        pytest.skip("this LYNX SHARE has no playlistMarkers (a stock build)")
