# lynx-share-mcp

An MCP server that lets an AI coding agent (Claude Code, Codex or Antigravity CLI) make music in
[LYNX SHARE](https://github.com/Ka1-S/LYNX-SHARE), the open-source FL Studio-style DAW, while you watch: it reads the
project, adds channels (built-in instruments or plugins such as Serum 2), shapes plugin sounds through their
parameters, writes notes, builds patterns and the playlist, plays and undoes. Every edit is one undo step in the app,
so you can take back anything with Cmd+Z.

> **Uses LYNX SHARE's official Remote Control API** (`lynx-control/1`, LYNX SHARE 0.1.28 and later; see
> [docs/REMOTE_CONTROL.md](https://github.com/Ka1-S/LYNX-SHARE/blob/main/docs/REMOTE_CONTROL.md)). It is off by
> default: turn on **Settings > General > Remote control** in LYNX SHARE, or let `lynx_launch` start the app with it
> on. Earlier versions of this server needed the `control-socket` fork; this one does not.

## Requirements

- macOS or Linux (tested); Windows untested
- Python 3.10+ and Git
- LYNX SHARE 0.1.28 or later (an official release is fine)
- Claude Code, Codex and/or Antigravity CLI (`agy`)

## Install

> **Using an AI agent?** Paste this into Claude Code or Codex and it will do the whole setup:
> *"Follow https://github.com/calvinw/LynxShareMCP/blob/main/docs/AGENT_SETUP.md to set up LYNX SHARE and the
> lynx-share MCP server."*

**1. Install LYNX SHARE.** On a Mac with Apple Silicon, take the
[calvinw/LYNX-SHARE fork's](https://github.com/calvinw/LYNX-SHARE/releases/latest) prebuilt app (every tool of this
server, including `listen` and the Playlist marker tools): download `LYNX-remote-api-ui-<date>-macos-arm64.zip`, unzip it and put `LYNX.app` in
`~/lynx-share`. It is not notarized, so the first time Control-click it and choose **Open** (on macOS 15+, try once,
then System Settings > Privacy & Security > **Open Anyway**), or run
`xattr -dr com.apple.quarantine ~/lynx-share/LYNX.app`. On an Intel Mac or Linux, build the fork (below) or use an
official release from [Ka1-S/LYNX-SHARE releases](https://github.com/Ka1-S/LYNX-SHARE/releases) (fewer tools).

**2. Install this server:**

```sh
mkdir -p ~/lynx-share && cd ~/lynx-share
git clone https://github.com/calvinw/LynxShareMCP.git
cd LynxShareMCP
./install.sh
```

`install.sh` creates `.venv`, finds the LYNX binary (a `LYNX-SHARE` build next to this folder or in `~/lynx-share`,
then `~/lynx-share/LYNX.app`, else `/Applications/LYNX.app`), and registers the server as `lynx-share` with every client it finds:

```sh
./install.sh                    # Claude Code, Codex and Antigravity CLI, whichever are installed
./install.sh --claude           # only Claude Code (user scope: all your projects)
./install.sh --codex            # only Codex (~/.codex/config.toml)
./install.sh --agy              # only Antigravity CLI (agy mcp add)
./install.sh --lynx /path/to/LYNX
```

Restart the client afterwards so it loads the tools. Run `./install.sh` again after moving either folder.

### Building LYNX SHARE yourself

Optional: an official release is all you need. To build from source instead, build the
[calvinw/LYNX-SHARE](https://github.com/calvinw/LYNX-SHARE) fork: its default `remote-api-ui` branch adds saving,
pause, selecting a channel or opening the piano roll, loading sounds and writing notes while playing. You need CMake
3.22+ and a C++20 compiler; on Linux, LYNX SHARE's build dependencies first (see its README). Build next to this
folder, then run `./install.sh` again:

```sh
cd ~/lynx-share
git clone --depth 1 https://github.com/calvinw/LYNX-SHARE.git
cd LYNX-SHARE
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --target LYNX -j        # the first build takes a while
```

### Registering by hand

```sh
claude mcp add --scope user --transport stdio lynx-share \
  -e LYNX_BIN=/path/to/LYNX -- /path/to/LynxShareMCP/.venv/bin/python -m lynx_share_mcp

codex mcp add lynx-share --env LYNX_BIN=/path/to/LYNX -- /path/to/LynxShareMCP/.venv/bin/python -m lynx_share_mcp

agy mcp add --env LYNX_BIN=/path/to/LYNX lynx-share /path/to/LynxShareMCP/.venv/bin/python -m lynx_share_mcp
```

On macOS the binary is inside the app bundle: `/Applications/LYNX.app/Contents/MacOS/LYNX` for a release,
`LYNX-SHARE/build/LYNX_artefacts/Release/LYNX.app/Contents/MacOS/LYNX` for a build.
On Linux it is `LYNX-SHARE/build/LYNX_artefacts/Release/LYNX`.

## Use

Ask the agent to start LYNX SHARE, optionally with a project:

> Launch LYNX SHARE and open ~/Music/song.lynx

> Make a 4-bar lo-fi beat at 85 BPM with a kick, snare, hats and a Rhodes-style chord pattern, then play it

> The bass clashes with the chords in bar 3, fix it

It calls `lynx_launch`, which starts the app with its window and Remote Control on (`LYNX_CONTROL_ENABLED=1`). Or open
LYNX SHARE yourself and turn on Settings > General > Remote control; the server finds it through the app's private
discovery record (port and token) in LYNX's settings folder.

You can keep editing in the window too; every edit is checked against the project revision the agent last read, so
an edit planned on a stale view is refused instead of landing in the wrong place.

> Shape Serum 2 on the "Lead" channel: filter 1 on, low-pass, cutoff around 40%, and push Macro 1 up

The agent searches the plugin's parameters by name (`plugin_params`) and sets several at once as one undo step
(`set_plugin_params`). Values are normalized 0..1; each parameter's display value (e.g. `425`, `MG Low 12`, `On`)
says what it means. Switch and menu parameters snap to their steps (prefer the VST3 of a plugin: AUs often do not
report steps).

## Tools

| Group | Tools |
|---|---|
| App | `lynx_launch`, `lynx_status` |
| Reading | `get_project_state` (a summary with the song's form, or `detail="full"`), `get_notes`, `list_instruments` |
| Music analysis | `analyze_pattern` (key, chords, Roman numerals), `check_bass` (bass notes against the chords) |
| Channels | `add_channel`, `set_channel`, `replace_instrument`, `delete_channel` |
| Plugin sounds and effects | `plugin_params`, `set_plugin_params` (a channel's plugin or a mixer effect), `list_effects`, `get_effects`, `add_effect`, `remove_effect` |
| Sounds | `find_sounds`, `load_sound`, `selected_sound`, `save_preset` (loading/saving need a `remote-api-ui` build) |
| Patterns and notes | `add_pattern`, `clone_pattern`, `rename_pattern`, `delete_pattern`, `write_notes` (keys or note names like `"Bb2"`), `clear_notes` |
| Playlist and mixer | `place_pattern`, `place_sample` (a sample as an audio clip, e.g. the Browser's selection; `remote-api-ui`), `delete_clip`, `set_track` (track on/off, solo, name; `remote-api-ui`), `set_tempo`, `set_mixer_track` (levels; `name` renames, `remote-api-ui`), `get_mixer` and `route_mixer` (sends, buses, sidechain; `remote-api-ui`) |
| Transport | `play`, `pause`, `stop`, `transport_status`, `select` |
| Markers and loops | `list_markers` (markers, sections, the loop, what playback loops), `add_marker`, `rename_marker`, `delete_marker`, `set_loop` (bars, inclusive), `loop_section`, `clear_loop`, `go_to_marker`, `play_section` (once, stopping at its end); `remote-api-ui` with `playlistMarkers` / `sectionPlayback` |
| Listening | `listen` (what the Master plays, to a local WAV, while it keeps playing; `remote-api-ui` with `listen`) |
| Project | `save_project`, `new_project`, `undo`, `redo`, `remote_call` (any Remote Control operation) |

Channels and patterns are named by id, name or index. Positions and lengths are in beats by default
(`unit="ticks"` for raw ticks).

With an official release, five things stay manual because the Remote Control API does not offer them yet: saving
(Cmd+S), starting a new project, pause, playing from a position, and selecting a channel or opening the piano roll.
`save_project`, `new_project`, `pause`, `play(from_position=...)` and `select(channel=..., piano_roll=True)` say so
when called; everything else works. `select` can still change the current pattern and the mode, as an undo step.

Not possible through an official release's API yet: shaping the built-in Synth's sound, loading samples, editing
while playing, and setting a plugin parameter from text such as "800 Hz". A build of calvinw/LYNX-SHARE's
`remote-api-ui` branch adds loading sounds (`load_sound`, including the Browser's selection via `selected_sound`,
and Serum 2's own factory presets), dropping samples on the playlist as audio clips (`place_sample`), saving plugin
presets, and editing while the song plays: every edit tool works without stopping (plugin knobs turn live and are not
undo steps).

Where sounds come from: LYNX SHARE ships no samples. `find_sounds` searches what LYNX's Browser indexes: FL Studio's
`Patches` folder (the Packs of drums, risers, vocals and FL synth presets) when FL Studio is installed (any version,
the free trial included), LYNX's own Presets, `~/Music` and your SoundFonts; `everywhere=True` adds Documents,
Downloads and Desktop. Without FL Studio there are no Packs: use the built-in instruments, plugins such as Serum 2
(its factory presets are found where Serum installs them), and your own samples in `~/Music`.

Listening (a `remote-api-ui` build whose status capabilities include `listen`): `listen()` captures the next whole
pass of the loop that is playing, after the Master's fader, so every unsaved instrument, effect and mixer change is in
it, without stopping, seeking or soloing anything. `listen(loops=2)` takes two passes with their join intact,
`listen(seconds=10)` the next ten seconds, and `listen(last_seconds=15)` the newest 15 seconds LYNX's Audio logger
remembers (Tools > Audio logger must be on; it also works while stopped; choose its new "Post fader" position to
include the master volume). Limits: 8 loops, 120 s of audio per file, and up to 120 s waiting for the next pass to
begin. The result is a 32-bit float stereo WAV at the device rate in LYNX's private `LYNX listen` temporary folder
(kept 30 minutes; a LYNX started with `LYNX_PROFILE_DIR` keeps its own in `<profile>/cache/LYNX listen`) with its
frames, seconds, peak/RMS, the loop's bounds and the frames where passes join (for `seconds`, `loopWraps` counts every
pass start heard in the file: a Song-mode wrap or a Pattern-mode repetition, as Pattern mode never wraps the
transport), `latencySamples` (the Master's delay compensation) and `alignmentSamples` (how far the capture was moved
for it: the latency for loops, 0 for seconds);
`pcm16=True` also writes a 16-bit PCM copy for audio inputs that need one. The tool returns a path: an agent has only
heard the audio once it gives that file to an audio-capable input. A loops capture fails cleanly (playback carries on,
nothing is kept) if the transport stops, the playhead jumps, the loop changes or the audio device restarts; playback
that does not repeat needs `seconds`. A stock build answers with what it needs.

Markers and sections (a `remote-api-ui` build with `playlistMarkers`): a section runs from a plain named Playlist
marker to the next one (the last to the song's end); time signatures, key changes and marker actions are listed but are
not boundaries. Bars are 1-based and inclusive: `set_loop(5, 8)` loops bars 5-8 and wraps just before bar 9;
`loop_section("Verse")` loops that section. Loop changes keep playing or stopped as it is unless `start_playback=True`;
`clear_loop()` lets the whole song repeat again. `go_to_marker("Hook")` refuses a marker outside an active loop.
`play_section("Hook")` (`sectionPlayback`) plays it once and stops at its end exactly, keeping the loop range for
afterwards. Marker edits are one undo step each; loop edits are not undo steps, as the ruler's. `listen` follows
whatever loops: loop a section, then listen.

[docs/REMOTE_API.md](docs/REMOTE_API.md) maps each tool to the API operations behind it and collects what we learned
about plugin parameters (Serum 2's 2,600 parameters, menu steps, AU vs VST3, renamed macros).

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `LYNX_BIN` | a `LYNX-SHARE/build` next to this repo | the LYNX binary `lynx_launch` starts (set by `install.sh`) |
| `LYNX_CONTROL_DISCOVERY` | LYNX's settings folder | an absolute path to the app's discovery record (also passed to the app) |
| `LYNX_MCP_LOG_LEVEL` | `INFO` | server log level (logs go to stderr) |

The app's own output from `lynx_launch` goes to `$TMPDIR/lynx-share-mcp-app.log`.

## Troubleshooting

- **"Remote Control is not on"**: turn on Settings > General > Remote control, or ask the agent to call `lynx_launch`.
- **"stop playback ..."**: the API refuses edits while playing; stop first (a `remote-api-ui` build lets
  `write_notes` / `clear_notes` through).
- **"Project changed since it was read"**: someone edited in the window in between; the agent reads again and retries.
- **A menu parameter is refused ("did not retain")**: the plugin did not accept a value between its steps; use the
  VST3 version of the plugin, which reports them.
- **A search for "macro" finds nothing**: the preset renamed Serum 2's macros (e.g. `HPF CUTOFF`, `REVERB`); search
  for those names instead.
- **"... cannot save / pause through Remote Control"**: expected with an official release; save with Cmd+S.

## Test

The end-to-end tests open a LYNX window with Remote Control on in a throwaway settings profile (copying your plugin
scan, so Serum 2 is found on a Mac that has it) and close it at the end:

```sh
LYNX_BIN=../LYNX-SHARE/build/LYNX_artefacts/Release/LYNX.app/Contents/MacOS/LYNX .venv/bin/pytest -v   # macOS
LYNX_BIN=../LYNX-SHARE/build/LYNX_artefacts/Release/LYNX .venv/bin/pytest -v                           # Linux
```

With a stock build, the tests of the `remote-api-ui` additions (save, pause, select; notes while playing; the
Browser selection; listening; Playlist markers) are skipped; with a `remote-api-ui` build they all run. The unit tests need no LYNX:

```sh
.venv/bin/pytest -q tests/test_library.py tests/test_theory.py tests/test_listening.py tests/test_markers.py
```

Last run for 0.6.0: the fork `remote-api-ui-2026.12.19`, 29 pass; the official 0.1.34 release, 19 pass and 10 skip.

## License

MIT for this server. LYNX SHARE is AGPL-3.0. The two are separate programs that talk over a local connection.
