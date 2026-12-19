# Set up LYNX SHARE + the lynx-share MCP server

Instructions for an AI coding agent (Claude Code or Codex). Goal: put the LYNX SHARE DAW and the `lynx-share` MCP
server in `~/lynx-share`, so the agent can make music in LYNX SHARE. Work through the steps in order, run the
commands yourself, and report what you did.

Everything goes in one folder:

```
~/lynx-share/
├── LYNX.app        the DAW (the calvinw/LYNX-SHARE fork's prebuilt app; macOS on Apple Silicon)
└── LynxShareMCP/   the MCP server (Python), registered with Claude Code / Codex
```

- The fork (all of the MCP's tools, including `listen` and the Playlist marker tools): https://github.com/calvinw/LYNX-SHARE/releases
- The MCP server: https://github.com/calvinw/LynxShareMCP
- The official LYNX SHARE, a fallback with fewer tools: https://github.com/Ka1-S/LYNX-SHARE/releases

## 0. Check the machine

```sh
uname -sm            # "Darwin arm64" = a Mac with Apple Silicon: the prebuilt fork app runs here
git --version
python3 --version    # 3.10 or newer
```

Tell the user if Git or Python 3.10+ is missing (on macOS, `xcode-select --install` gives Git; Python from
python.org or Homebrew), and stop until they have them.

- **Darwin arm64**: do step 1.
- **Darwin x86_64 (an Intel Mac) or Linux**: the prebuilt fork app does not run there. Do step 1b instead.

## 1. Install the fork's app into ~/lynx-share (Mac, Apple Silicon)

The fork's newest release carries the app as `LYNX-remote-api-ui-<date>-macos-arm64.zip`. Download it, unpack it
into `~/lynx-share` (replacing an older `LYNX.app` there, nothing else), and clear the download quarantine:

```sh
mkdir -p ~/lynx-share && cd ~/lynx-share
ZIP_URL=$(curl -fsSL https://api.github.com/repos/calvinw/LYNX-SHARE/releases/latest \
  | python3 -c 'import json,sys; r=json.load(sys.stdin); print(next(a["browser_download_url"] for a in r["assets"] if a["name"].endswith("-macos-arm64.zip")))')
echo "$ZIP_URL"
TMP=$(mktemp -d) && curl -fL -o "$TMP/LYNX.zip" "$ZIP_URL"
ditto -x -k "$TMP/LYNX.zip" "$TMP/app"
rm -rf ~/lynx-share/LYNX.app && mv "$TMP/app/LYNX.app" ~/lynx-share/
rm -rf "$TMP"
xattr -dr com.apple.quarantine ~/lynx-share/LYNX.app
lipo -archs ~/lynx-share/LYNX.app/Contents/MacOS/LYNX      # should print arm64 (this does not start LYNX)
```

The app is free software without an Apple Developer ID, so it is not notarized; that is why the last line clears
the quarantine flag. If that command is not allowed, ask the user to open `~/lynx-share/LYNX.app` once in Finder
by Control-clicking it and choosing Open (on macOS 15+: try to open it, then System Settings > Privacy & Security >
Open Anyway).

If the release has no `-macos-arm64.zip`, tell the user and use step 1b.

The binary the MCP server needs is `~/lynx-share/LYNX.app/Contents/MacOS/LYNX`. Go to step 2.

## 1b. Other machines: build the fork, or use the official release

**Build the fork** (all tools; needs CMake 3.22+, Ninja or Make, a C++20 compiler — Xcode command line tools on
macOS — and on Linux LYNX SHARE's build dependencies from its README). Ask the user first: the first build takes
10-30 minutes.

```sh
mkdir -p ~/lynx-share && cd ~/lynx-share
git clone --depth 1 https://github.com/calvinw/LYNX-SHARE.git
cd LYNX-SHARE
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --target LYNX -j
```

The binary is `~/lynx-share/LYNX-SHARE/build/LYNX_artefacts/Release/LYNX.app/Contents/MacOS/LYNX` (macOS) or
`~/lynx-share/LYNX-SHARE/build/LYNX_artefacts/Release/LYNX` (Linux).

**Or the official release** (no build; fewer tools: no `listen`, no markers or loops, no saving, no edits while playing). On an Intel
Mac, the newest `LYNX-…-macos-universal.dmg` from https://github.com/Ka1-S/LYNX-SHARE/releases into
`/Applications`; on Linux, the newest `LYNX-…-x86_64.AppImage` at `~/lynx-share/LYNX.AppImage`, `chmod +x`. All
official releases are marked pre-release, so take the newest from `releases?per_page=1`, not `releases/latest`.

## 2. Install the MCP server into ~/lynx-share

```sh
cd ~/lynx-share
git clone https://github.com/calvinw/LynxShareMCP.git 2>/dev/null || git -C LynxShareMCP pull --ff-only
cd LynxShareMCP
./install.sh
```

`install.sh` makes a `.venv`, installs the server, finds LYNX (`~/lynx-share/LYNX-SHARE`'s build, then
`~/lynx-share/LYNX.app`, then `/Applications/LYNX.app`) and registers the server as `lynx-share` (user scope) with
Claude Code, Codex and Antigravity CLI, whichever are installed. For the Linux AppImage, or to pick a binary, pass
it: `./install.sh --lynx ~/lynx-share/LYNX.AppImage`.

Check the output: the `LYNX SHARE:` line must name the binary from step 1 (or 1b), and each client must say
registered. Then:

```sh
claude mcp list      # Claude Code: lists lynx-share
codex mcp list       # Codex: lists lynx-share
```

## 3. Finish

Tell the user to **restart Claude Code / Codex** so the `lynx-share` tools load. After the restart they can ask,
for example:

> Launch LYNX SHARE and make a 4-bar lo-fi beat at 85 BPM, then play it

> Listen to the loop and tell me what you hear

> Add markers Intro at bar 1, Verse at bar 5 and Hook at bar 9, then loop the verse

`lynx_launch` opens LYNX with Remote Control on. If they open LYNX themselves instead, they turn on
**Settings > General > Remote control**.

Good to know:
- Every edit is one undo step (Cmd+Z). The agent saves only when asked.
- `listen` writes a WAV the agent can hear only if it can take audio input; reading the numbers is not listening.
- With the official release instead of the fork: no saving, pause, new project, play from a position, piano roll,
  loading sounds, `listen` or the marker and loop tools, and edits wait for stop. Those tools say so.

## Troubleshooting

- **"Remote Control is not on"**: call `lynx_launch`, or turn on Settings > General > Remote control.
- **install.sh: "no LYNX SHARE binary found"**: rerun with `./install.sh --lynx /path/to/LYNX`.
- **macOS says LYNX "cannot be opened" or "is damaged"**: the quarantine flag; run the `xattr` line of step 1.
- **"Bad CPU type in executable"**: the prebuilt app is for Apple Silicon; use step 1b.
- More: https://github.com/calvinw/LynxShareMCP#troubleshooting
