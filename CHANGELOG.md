# Changelog

## 0.6.0 (2026-12-19)

Tested with calvinw/LYNX-SHARE `remote-api-ui` at 2724202c8 (release `remote-api-ui-2026.12.19`; all 29 pass) and
the official LYNX SHARE 0.1.34 release (19 pass; the 10 tests of the fork's additions skip, checking first that each
tool says what it needs). Needs a `remote-api-ui` build from 2026-12-19 for the marker tools, from 2026-12-18 for
`listen`.


- **`listen`**: capture what LYNX's Master plays (after its fader) to a local 32-bit float WAV while playback goes on:
  the next whole pass(es) of the playing loop (`loops`, 1-8), the next `seconds` (up to 120), or the Audio logger's
  newest `last_seconds`. Returns the path, frames, levels, the loop's bounds and the joins between passes;
  `pcm16=True` adds a 16-bit PCM copy. Polls LYNX's `listen.start` / `listen.status` with a bounded deadline, releasing
  the connection between polls, and cancels the job if it gives up. Needs a calvinw/LYNX-SHARE `remote-api-ui` build
  with the `listen` capability (from after 2026-12-18); a stock build gets an error saying so.
  Timed captures report `loopKind`, `loopWraps` and `wrapOffsets` for every pass start heard in the file (Song-mode
  wraps and Pattern-mode repetitions), the Master's `latencySamples`, and `alignmentSamples` (loops: the latency;
  seconds: 0).

- **Playlist markers and sections** (calvinw/LYNX-SHARE `remote-api-ui` with `playlistMarkers`): `list_markers`
  (markers with 1-based bars and beats, the sections they make, the song's end, the stored loop and what playback
  really loops), `add_marker` / `rename_marker` / `delete_marker` (plain markers only, one undo step each, duplicates
  refused), `set_loop(start_bar, end_bar)` (inclusive bars, or ticks), `loop_section(marker, end_marker=None)`,
  `clear_loop`, `go_to_marker` (refused outside an active loop). Loop changes keep playing or stopped unless
  `start_playback=True`. `play_section` (`sectionPlayback`) plays a section once and stops exactly at its end
  (`wait=True` returns when it has stopped). A stock build gets an error saying what it needs.

## 0.5.0 (2026-12-18)

Tested with the official LYNX SHARE 0.1.34 release (13 pass; the 8 tests of the fork's additions skip) and with
calvinw/LYNX-SHARE `remote-api-ui` at 38d59e35c (2026-12-18; all 21 pass).

Needs calvinw/LYNX-SHARE `remote-api-ui` built from 2026-12-17 or later for the first two; stock LYNX SHARE skips them.

- **Edit while the song plays.** On a build whose status reports `editsWhilePlaying`, every edit tool works without
  stopping: adding channels, patterns and clips, renames, tempo, effects, instruments, sounds, undo / redo. Each is
  still one undo step. `set_plugin_params` on a hosted plugin (Serum 2) turns the knobs live on the running plugin
  (heard at once, saved with the project, not an undo step). Only restoring a preset in place on a running plugin
  still waits for stop.
- **`place_sample`** drops a sample on the playlist as an audio clip, the way dragging it from LYNX's Browser does
  (the waveform, the sample's own length at the tempo), not as a Sampler channel playing one note.
  `sound="selected"` takes the file highlighted in the Browser; a path or a list of paths works too.
  `reuse=True` (the default) plays repeat drops of a sample through its one audio-clip channel.
- Serum 2's own factory and user presets (`.SerumPreset`) show up in `find_sounds kind="plugin"` and load with
  `load_sound` (converted to a `.lynxpreset`, every setting kept). New dependency: `zstandard` (Python < 3.14).
- **Mixer routing** (needs a `remote-api-ui` build from 2026-12-18 with `mixerRouting`): `get_mixer` reads each
  mixer track's name, levels, route to the Master, sends and the channels feeding it; `route_mixer` adds or removes a
  send (level, pre-fader), routes a track only to a bus, or makes a sidechain link (FL's "Sidechain to this track"),
  refusing loops; `set_mixer_track` gains `name`. All work while playing, one undo step each.
- `delete_channel` and `delete_pattern` use the fork's `channel.delete` / `pattern.delete` (the Channel rack's and
  the Pattern menu's own Delete) when LYNX has them, so they work in projects with arrangements (every new LYNX
  project has one) and while playing.
- Fixed: `play(from_position=...)` reported the position from before the jump (LYNX applies it on its next audio
  block); it now waits briefly and reports the new one.
- Fixed: FL Studio's Toxic Biohazard / Morphine presets were looked for only in `/Applications/FL Studio 2025.app`;
  now in the FL folder LYNX's Browser found (any version or place, the trial included), else any `FL Studio*.app`.
  The README says where sounds come from (LYNX ships no samples; the Packs come with FL Studio).
- `install.sh` also registers with Antigravity CLI (`agy`, `--agy`). Install docs now use `~/lynx-share`.

## 0.4.0 (2026-12-11)

- Tested with the official LYNX SHARE 0.1.34-beta release (11 pass; the 4 tests of the fork's additions skip) and
  with calvinw/LYNX-SHARE release `remote-api-ui-2026.12.11` (0.1.34-beta + remote-api-ui; all 15 pass).

- `get_project_state` returns a summary by default, about a quarter of the full size (FL Studio's "Song For You"
  demo: 28 KB instead of 124 KB): channels and patterns without default fields, the song's **form** (bar ranges
  with the parts that come in and drop out) and each playlist track's clips as bar runs grouped by source.
  `detail="full"` gives the previous output, now with every clip (it stopped at 250 before).
- `get_notes` is compact by default (about 80% smaller): position, length, key and its name ("Bb2", middle C =
  C4), and other fields only when they are not their default; `format="full"` gives every field. It also reports
  the pattern's length.
- `write_notes` accepts note names: `{"note": "Bb2"}` instead of `{"key": 46}`.
- New tools for operations LYNX already had: `clone_pattern` (a copy with its notes, for variations),
  `replace_instrument` (another instrument on a channel, notes kept), and effects on mixer tracks: `list_effects`,
  `get_effects`, `add_effect`, `remove_effect`. `plugin_params` / `set_plugin_params` also take an effect
  (`mixer_track` + `slot`), LYNX's own effects included.
- Music analysis: `analyze_pattern` names a pattern's chords (following the chord attacks, so pushed chords are
  caught), gives the song's key from all pitched patterns and the Roman numerals; `check_bass` checks every bass
  note against the chord sounding above it and lists the ones outside it (short: passing note; long: clash).

## 0.3.0 (2026-12-05)

- Fix: `set_track` and `set_channel` level changes take the revision guard right before the write and retry once
  when the project moved in between (e.g. playback or the user touched the window), instead of failing with
  "changed".

- `set_track` switches playlist tracks on/off (the header's mute switch), solos them or renames one; it works while
  playing. `get_project_state` lists the tracks with their switches. `set_channel` / `set_mixer_track` volume, pan
  and mute work while playing too. Needs `playlist.tracks` / the `tracksWhilePlaying` and `levelsWhilePlaying`
  capabilities (calvinw/LYNX-SHARE remote-api-ui).

- `write_notes` and `clear_notes` work while LYNX plays, on a build whose status reports the `notesWhilePlaying`
  capability (calvinw/LYNX-SHARE remote-api-ui): notes change inside a running loop, one undo step each.
- `selected_sound` reports the file highlighted in LYNX's Browser; `load_sound(sound="selected")` loads it, so the
  user can pick a sample by ear and say "use this one". Needs `browser.selection` (remote-api-ui).
- `find_sounds` searches the sounds LYNX can load (its Browser index: samples, FL synth presets, SoundFont
  presets, saved plugin presets); `load_sound` puts one on a channel. Needs `channel.load_file` (remote-api-ui).
- `save_preset` saves a channel's hosted plugin (e.g. Serum 2) as a `.lynxpreset`; `load_sound` loads one back;
  `find_sounds kind="plugin"` lists them. Needs a LYNX build with `channel.save_preset` (calvinw/LYNX-SHARE
  remote-api-ui).

## 0.2.1 (2026-11-26)

- Fix: `write_notes` works with LYNX SHARE 0.1.30 and later, which require every note's `expression` (MPE
  curves). It is sent only to a LYNX that wants it, so 0.1.28 and 0.1.29 keep working.
- Docs: `docs/AGENT_SETUP.md`, step-by-step setup instructions for an AI agent (official LYNX SHARE release +
  this server), linked from the README.
- Docs: the README describes the official LYNX SHARE release only; the optional source build no longer points
  at a fork.

## 0.2.0 (2026-11-17)

Moves to LYNX SHARE's official Remote Control API (`lynx-control/1`, LYNX SHARE 0.1.28 and later). The
`control-socket` fork is no longer needed.

- New: `plugin_params` and `set_plugin_params` for plugin sounds such as Serum 2: search parameters by name, set
  several as one undo step, and snap menu values to their steps.
- New: `set_mixer_track`, `list_instruments` (built-ins and scanned plugins), `new_project`, and `remote_call`, which
  can run any API operation.
- Channels and patterns can be named by id, exact name or index.
- Edits are guarded by the project revision, so an edit planned before a change in the window is refused instead of
  applied in the wrong place.
- `save_project`, `new_project`, `pause`, `play(from_position=...)` and `select(channel, piano_roll)` need the
  `remote-api-ui` additions; on a stock build they say they are unavailable.
- Removed: `set_synth` (the API cannot reach the built-in Synth), `get_history`, `apply_commands`, `list_plugins`
  (now `list_instruments`), sample channels. Velocity is now 0..1 and note pan -1..1, as in the API.
- Works with an official LYNX SHARE release: `install.sh` also finds `/Applications/LYNX.app`, and the README installs
  from the release instead of building.
- End-to-end tests run in a throwaway LYNX profile.

## 0.1.0 (2026-11-14)

First release, for the `control-socket` branch of calvinw/LYNX-SHARE.
