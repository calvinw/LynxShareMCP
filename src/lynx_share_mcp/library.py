"""Search the sounds LYNX SHARE can load: samples, FL synth presets and SoundFont presets (stdlib only).

Reads the indexes LYNX keeps of its Browser folders (browser-index.txt) and of every SoundFont it found
(soundfont-index.txt) in LYNX's profile folder. By default only the sound libraries are searched (FL Studio's
Patches, LYNX's Presets, ~/Music, SoundFont folders), not Documents/Downloads/Desktop, which hold the user's own
renders and stems.

A sound's id is its file path; a SoundFont preset adds "#bank:program". `load_sound` takes the id.
"""
from __future__ import annotations

import os
import platform
import re
from functools import lru_cache
from pathlib import Path

from . import serum_preset

AUDIO = {".wav", ".flac", ".ogg", ".mp3", ".aif", ".aiff", ".wv"}
# FL generators whose presets LYNX converts to its built-in Synth (BrowserComponent / core/FlpImport.h)
CONVERTIBLE = {"3x osc", "sytrus", "harmor", "gms", "harmless", "minisynth", "fruity dx10", "dx10", "fruit kick",
               "ogun", "sakura"}
USER_DIRS = ("Documents", "Downloads", "Desktop")


def profile_dir() -> Path:
    env = os.environ.get("LYNX_PROFILE_DIR")
    if env:
        return Path(env)
    if platform.system() == "Darwin":
        return Path.home() / "Library/Application Support/LYNX"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "LYNX"


def _category(path: str, roots: list[str]) -> str:
    """'…/Patches/Packs/Drums/Kicks/x.wav' -> 'Packs/Drums/Kicks' (relative to its Browser root's parent)."""
    parent = str(Path(path).parent)
    best = ""
    for r in roots:
        if parent == r or parent.startswith(r + os.sep):
            if len(r) > len(best):
                best = r
    if not best:
        return Path(parent).name
    base = str(Path(best).parent)
    return os.path.relpath(parent, base)


def _generator(category: str) -> str | None:
    """The FL generator a .fst preset belongs to, from its folder ('Plugin presets/Generators/Sytrus/Pads')."""
    parts = Path(category).parts
    for i, p in enumerate(parts):
        if p in ("Generators", "Channel presets") and i + 1 < len(parts):
            return parts[i + 1]
    return None


GENERATORS = "Data/Patches/Plugin presets/Generators"


def fl_generators(roots: list[str]) -> Path | None:
    """FL Studio's 'Plugin presets/Generators' folder: the one LYNX's Browser found (any FL version or place,
    a trial install too), else the newest FL Studio app in /Applications or ~/Applications. None without FL."""
    for r in roots:
        if r.replace(os.sep, "/").endswith(GENERATORS) and Path(r).is_dir():
            return Path(r)
    found = []
    for apps in (Path("/Applications"), Path.home() / "Applications"):
        found += [d / "Contents/Resources/FL" / GENERATORS for d in apps.glob("FL Studio*.app")]
    found = sorted(d for d in found if d.is_dir())
    return found[-1] if found else None


@lru_cache(maxsize=4)
def _load(index_mtime: float, sf_mtime: float, everywhere: bool) -> tuple[dict, ...]:
    prof = profile_dir()
    out: list[dict] = []
    home_user = [str(Path.home() / d) for d in USER_DIRS]
    bi = prof / "browser-index.txt"
    roots: list[str] = []
    if bi.exists():
        cur = None
        for line in bi.read_text(errors="replace").splitlines():
            tag, _, rest = line.partition("\t")
            if tag == "R":
                roots.append(rest)
            elif tag == "D":
                cur = rest.partition("\t")[2]
                if not everywhere and any(cur == u or cur.startswith(u + os.sep) for u in home_user):
                    cur = None
            elif tag == "F" and cur:
                ext = Path(rest).suffix.lower()
                path = os.path.join(cur, rest)
                cat = _category(path, roots)
                if ext in AUDIO:
                    out.append({"sound": path, "kind": "sample", "name": Path(rest).stem, "category": cat})
                elif ext in (".tbio", ".mrp"):  # Toxic Biohazard / Morphine: LYNX plays them natively
                    gen = "Toxic Biohazard" if ext == ".tbio" else "Morphine"
                    out.append({"sound": path, "kind": "preset", "name": Path(rest).stem, "category": cat,
                                "generator": gen})
                elif ext in (".fst", ".gmsynth"):
                    gen = _generator(cat)
                    if "Mixer presets" in cat or not gen or gen.lower() not in CONVERTIBLE:
                        continue
                    out.append({"sound": path, "kind": "preset", "name": Path(rest).stem, "category": cat,
                                "generator": gen})
    # LYNX's Browser index leaves out Toxic Biohazard's .tbio and Morphine's .mrp: list FL's folders of them directly
    gens = fl_generators(roots)
    for gen, ext in (("Toxic Biohazard", ".tbio"), ("Morphine", ".mrp")):
        for f in sorted((gens / gen).rglob("*" + ext)) if gens and (gens / gen).is_dir() else []:
            out.append({"sound": str(f), "kind": "preset", "name": f.stem,
                        "category": str(f.parent.relative_to(gens.parent)), "generator": gen})
    sfi = prof / "soundfont-index.txt"
    if sfi.exists():
        font = None
        for line in sfi.read_text(errors="replace").splitlines():
            f = line.split("\t")
            if f[0] == "F" and len(f) >= 4:
                font = (f[3], f[4] if len(f) > 4 else Path(f[3]).stem)
            elif f[0] == "P" and font and len(f) >= 4:
                out.append({"sound": f"{font[0]}#{f[1]}:{f[2]}", "kind": "soundfont", "name": f[3],
                            "category": f"SoundFont: {font[1]}"})
    seen, uniq = set(), []
    for e in out:  # the same file can be indexed under two roots
        if e["sound"] not in seen:
            seen.add(e["sound"])
            uniq.append(e)
    return tuple(uniq)


def plugin_presets() -> list[dict]:
    """Hosted-plugin presets: the user's .lynxpreset files (<profile>/Presets/Plugins/<plugin>/*.lynxpreset)
    plus Xfer Serum 2's Factory and User .SerumPreset library. Read fresh every time: they change while LYNX runs."""
    root = profile_dir() / "Presets" / "Plugins"
    out = []
    for f in sorted(root.glob("*/*.lynxpreset")) if root.is_dir() else []:
        out.append({"sound": str(f), "kind": "plugin", "name": f.stem, "category": f"Plugin presets/{f.parent.name}",
                    "plugin": f.parent.name})
    out.extend(serum_preset.list_presets())
    return out


def entries(everywhere: bool = False) -> tuple[dict, ...]:
    prof = profile_dir()
    m = lambda p: p.stat().st_mtime if p.exists() else 0.0
    return tuple(plugin_presets()) + _load(m(prof / "browser-index.txt"), m(prof / "soundfont-index.txt"), everywhere)


def search(query: str = "", kind: str | None = None, limit: int = 25, everywhere: bool = False) -> dict:
    """Words must all appear in the sound's name or folder (case-insensitive); a | separates alternatives inside
    a word ("piano|keys"). Name matches rank first. -> {"total", "results": [...], "categories": {...}}"""
    words = [w for w in re.split(r"\s+", query.lower().strip()) if w]
    hits = []
    for e in entries(everywhere):
        if kind and e["kind"] != kind:
            continue
        name, cat = e["name"].lower(), (e["category"] + " " + e.get("generator", "") + " " + e.get("plugin", "")).lower()
        score = 0
        for w in words:
            alts = w.split("|")
            if any(a in name for a in alts):
                score += 2
            elif any(a in cat for a in alts):
                score += 1
            else:
                break
        else:
            hits.append((-score, len(e["category"]), e["category"], e["name"], e))
    hits.sort(key=lambda h: h[:4])
    cats: dict[str, int] = {}
    for h in hits:
        cats[h[4]["category"]] = cats.get(h[4]["category"], 0) + 1
    top = dict(sorted(cats.items(), key=lambda kv: -kv[1])[:15])
    return {"total": len(hits), "results": [h[4] for h in hits[:limit]], "categories": top}


def parse_sound(sound: str) -> tuple[str, int | None, int | None]:
    """'…/font.sf2#0:4' -> (path, 0, 4); a plain path -> (path, None, None)."""
    m = re.match(r"^(.*\.sf[23])#(\d+):(\d+)$", sound, re.I)
    if m:
        return m[1], int(m[2]), int(m[3])
    return sound, None, None
