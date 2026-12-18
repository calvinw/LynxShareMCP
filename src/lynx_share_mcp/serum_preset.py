"""Discover and convert Xfer Serum 2 .SerumPreset files into LYNX .lynxpreset files (stdlib + zstd).

Serum 2 .SerumPreset files and Serum 2's VST3 IComponent state share the same binary layout:
  b"XferJson\\0" + uint64_le(header_len) + utf8_json_header + uint32_le(uncompressed_len) + uint32_le(2) + zstd(cbor)

The only structural difference is in the top-level CBOR map and JSON header:
  - .SerumPreset has fileType="SerumPreset", version=4.0, plus UI/metadata keys
  - VST3 IComponent has component="processor", version=9.0

Patching only the top-level CBOR map preserves every nested oscillator, wavetable, multisample,
filter, modulation and FX value bit-for-bit.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

SERUM2_VST3_ID = "VST3-Serum 2-a59c2861-c441d38e"

_JUCE_ALPHA = ".ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+"
_SERUM_UI_KEYS = {
    "fileType",
    "version",
    "ClipPlayer",
    "Filter",
    "GranularOsc",
    "MultiSampleOsc",
    "Osc",
    "SerumGUI",
    "SpectralOsc",
    "WTOsc",
    "arpBankDisplayName",
    "clipBankDisplayName",
    "presetAuthor",
    "presetDescription",
    "presetName",
}


def preset_roots() -> list[Path]:
    """Folders containing Serum 2 .SerumPreset files (Factory & User)."""
    env = os.environ.get("SERUM2_PRESETS_DIR")
    if env:
        p = Path(env).expanduser()
        return [p] if p.is_dir() else []
    candidates: list[Path] = []
    if platform.system() == "Darwin":
        candidates = [
            Path("/Library/Audio/Presets/Xfer Records/Serum 2 Presets/Presets"),
            Path.home() / "Library/Audio/Presets/Xfer Records/Serum 2 Presets/Presets",
        ]
    elif platform.system() == "Windows":
        candidates = [
            Path.home() / "Documents/Xfer/Serum 2 Presets/Presets",
        ]
    return [c for c in candidates if c.is_dir()]


def list_presets() -> list[dict]:
    """Return find_sounds-compatible entries for all Serum 2 .SerumPreset files."""
    out: list[dict] = []
    seen: set[str] = set()
    for root in preset_roots():
        for f in sorted(root.rglob("*.SerumPreset")):
            path = str(f)
            if path in seen:
                continue
            seen.add(path)
            rel_parent = f.parent.relative_to(root)
            cat = "Serum 2" if str(rel_parent) == "." else f"Serum 2/{rel_parent.as_posix()}"
            out.append({
                "sound": path,
                "kind": "plugin",
                "name": f.stem,
                "category": cat,
                "plugin": "Serum 2",
            })
    return out


def _juce_b64_encode(data: bytes) -> str:
    """JUCE MemoryBlock::toBase64Encoding() (6-bit LSB-first, custom alphabet, no trailing pad)."""
    out = [f"{len(data)}."]
    n = len(data)
    i = 0
    while i < n:
        rem = n - i
        b0 = data[i]
        b1 = data[i + 1] if rem > 1 else 0
        b2 = data[i + 2] if rem > 2 else 0
        v = b0 | (b1 << 8) | (b2 << 16)
        out.append(_JUCE_ALPHA[v & 63])
        out.append(_JUCE_ALPHA[(v >> 6) & 63])
        if rem > 1:
            out.append(_JUCE_ALPHA[(v >> 12) & 63])
        if rem > 2:
            out.append(_JUCE_ALPHA[(v >> 18) & 63])
        i += 3
    return "".join(out)


def _cbor_skip(buf: bytes, pos: int) -> int:
    ib = buf[pos]
    pos += 1
    mt = ib >> 5
    ai = ib & 31
    if ai < 24:
        val = ai
    elif ai == 24:
        val = buf[pos]
        pos += 1
    elif ai == 25:
        val = struct.unpack(">H", buf[pos:pos + 2])[0]
        pos += 2
    elif ai == 26:
        val = struct.unpack(">I", buf[pos:pos + 4])[0]
        pos += 4
    elif ai == 27:
        val = struct.unpack(">Q", buf[pos:pos + 8])[0]
        pos += 8
    elif ai == 31:
        while buf[pos] != 0xFF:
            pos = _cbor_skip(buf, pos)
        return pos + 1
    else:
        val = 0
    if mt in (0, 1, 7):
        return pos
    if mt in (2, 3):
        return pos + val
    if mt == 4:
        for _ in range(val):
            pos = _cbor_skip(buf, pos)
        return pos
    if mt == 5:
        for _ in range(val * 2):
            pos = _cbor_skip(buf, pos)
        return pos
    if mt == 6:
        return _cbor_skip(buf, pos)
    return pos


def _cbor_str(s: str) -> bytes:
    b = s.encode("utf-8")
    n = len(b)
    if n < 24:
        return bytes([0x60 | n]) + b
    if n < 256:
        return bytes([0x78, n]) + b
    return bytes([0x79]) + struct.pack(">H", n) + b


def _cbor_map_hdr(n: int) -> bytes:
    if n < 24:
        return bytes([0xA0 | n])
    if n < 256:
        return bytes([0xB8, n])
    return bytes([0xB9]) + struct.pack(">H", n)


def _zstd_decompress(data: bytes) -> bytes:
    try:
        import compression.zstd as cz  # Python 3.14+
        return cz.decompress(data)
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]
        return zstandard.ZstdDecompressor().decompress(data)
    except ImportError:
        pass
    zstd_bin = shutil.which("zstd")
    if not zstd_bin:
        raise RuntimeError("zstd is required to load .SerumPreset files (install zstd or Python zstandard)")
    res = subprocess.run([zstd_bin, "-d", "--stdout"], input=data, capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(f"zstd decompress failed: {res.stderr.decode(errors='replace').strip()}")
    return res.stdout


def _zstd_compress(data: bytes) -> bytes:
    try:
        import compression.zstd as cz  # Python 3.14+
        return cz.compress(data)
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]
        return zstandard.ZstdCompressor().compress(data)
    except ImportError:
        pass
    zstd_bin = shutil.which("zstd")
    if not zstd_bin:
        raise RuntimeError("zstd is required to load .SerumPreset files (install zstd or Python zstandard)")
    res = subprocess.run([zstd_bin, "-c"], input=data, capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(f"zstd compress failed: {res.stderr.decode(errors='replace').strip()}")
    return res.stdout


def convert_to_lynxpreset_text(preset_path: Path, plugin_id: str = SERUM2_VST3_ID) -> str:
    """Convert a .SerumPreset file into the text contents of a LYNX .lynxpreset file."""
    raw = preset_path.read_bytes()
    if raw[:9] != b"XferJson\x00" or len(raw) < 25:
        raise ValueError(f"Not a Serum 2 XferJson preset: {preset_path}")
    hlen = struct.unpack("<Q", raw[9:17])[0]
    body = raw[17 + hlen:]
    if len(body) < 12:
        raise ValueError(f"Truncated Serum 2 preset body: {preset_path}")

    cbor = _zstd_decompress(body[8:])
    ib = cbor[0]
    if (ib >> 5) != 5:
        raise ValueError(f"Unexpected CBOR root in {preset_path}")
    ai = ib & 31
    if ai == 24:
        count, pos = cbor[1], 2
    elif ai == 25:
        count, pos = struct.unpack(">H", cbor[1:3])[0], 3
    else:
        count, pos = ai, 1

    items: list[tuple[str, bytes, bytes]] = []
    for _ in range(count):
        k0 = pos
        k1 = _cbor_skip(cbor, k0)
        v1 = _cbor_skip(cbor, k1)
        kbytes = cbor[k0:k1]
        kai = kbytes[0] & 31
        kstr = kbytes[1 if kai < 24 else 2:].decode("utf-8", errors="replace")
        items.append((kstr, kbytes, cbor[k1:v1]))
        pos = v1

    kept = [(k, kb, vb) for (k, kb, vb) in items if k not in _SERUM_UI_KEYS]
    kept.append(("component", _cbor_str("component"), _cbor_str("processor")))
    kept.append(("version", _cbor_str("version"), b"\xfa" + struct.pack(">f", 9.0)))
    kept.sort(key=lambda x: x[0])

    new_cbor = _cbor_map_hdr(len(kept)) + b"".join(kb + vb for (_, kb, vb) in kept)
    zcomp = _zstd_compress(new_cbor)
    new_body = struct.pack("<II", len(new_cbor), 2) + zcomp
    digest = hashlib.md5(zcomp).hexdigest()

    proc_hdr = json.dumps({
        "component": "processor",
        "hash": digest,
        "product": "Serum2",
        "productVersion": "2.0.24",
        "url": "https://xferrecords.com/",
        "vendor": "Xfer Records",
        "version": 9.0,
    }, separators=(",", ":")).encode("utf-8")

    ic_bytes = b"XferJson\x00" + struct.pack("<Q", len(proc_hdr)) + proc_hdr + new_body
    ic_b64 = _juce_b64_encode(ic_bytes)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?> '
        f"<VST3PluginState><IComponent>{ic_b64}</IComponent></VST3PluginState>"
    ).encode("utf-8")
    vc2 = b"VC2!" + struct.pack("<I", len(xml)) + xml + b"\x00"

    name = preset_path.stem
    return (
        "LYNX plugin preset 1\n"
        f"name = {name}\n"
        "plugin = Serum 2\n"
        f"id = {plugin_id}\n"
        "format = VST3\n"
        f"state = {base64.b64encode(vc2).decode('ascii')}\n"
    )


def to_lynxpreset(preset_path: Path, cache_dir: Path | None = None, plugin_id: str = SERUM2_VST3_ID) -> Path:
    """Convert `preset_path` (.SerumPreset) to a cached .lynxpreset file and return its path."""
    preset_path = preset_path.expanduser().resolve()
    if not preset_path.is_file():
        raise FileNotFoundError(f"No such preset: {preset_path}")
    out_dir = cache_dir or (Path(tempfile.gettempdir()) / "lynx-serum2-presets")
    out_dir.mkdir(parents=True, exist_ok=True)
    st = preset_path.stat()
    key = hashlib.sha256(f"{preset_path}|{st.st_mtime_ns}|{st.st_size}|{plugin_id}".encode()).hexdigest()[:16]
    safe = "".join(c if c.isalnum() or c in " -_()" else "_" for c in preset_path.stem).strip() or "preset"
    target = out_dir / f"{safe}-{key}.lynxpreset"
    if not target.exists():
        target.write_text(convert_to_lynxpreset_text(preset_path, plugin_id=plugin_id), encoding="utf-8")
    return target
