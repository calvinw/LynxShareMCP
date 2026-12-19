"""library.py without LYNX: the user's plugin presets and Serum 2 .SerumPreset files are found and convertible."""
import base64
import json
import struct
from pathlib import Path

from lynx_share_mcp import library, serum_preset


def test_plugin_presets_found(tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_PROFILE_DIR", str(tmp_path))
    monkeypatch.setenv("SERUM2_PRESETS_DIR", str(tmp_path / "no-serum"))
    folder = tmp_path / "Presets" / "Plugins" / "Serum 2"
    folder.mkdir(parents=True)
    (folder / "Square Lead.lynxpreset").write_text("LYNX plugin preset 1\n")
    (folder / "notes.txt").write_text("not a preset")
    found = library.plugin_presets()
    assert [(e["name"], e["kind"], e["plugin"]) for e in found] == [("Square Lead", "plugin", "Serum 2")]
    r = library.search("serum lead", kind="plugin")
    assert r["total"] == 1 and r["results"][0]["sound"].endswith("Square Lead.lynxpreset")
    assert library.parse_sound(found[0]["sound"])[1] is None  # a path, no bank:program


def test_serum_presets_discovered_and_converted(tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_PROFILE_DIR", str(tmp_path))
    serum_dir = tmp_path / "SerumPresets" / "Factory" / "Piano"
    serum_dir.mkdir(parents=True)
    monkeypatch.setenv("SERUM2_PRESETS_DIR", str(tmp_path / "SerumPresets"))

    # Minimal valid XferJson + zstd(CBOR) .SerumPreset
    cbor = (
        serum_preset._cbor_map_hdr(3)
        + serum_preset._cbor_str("fileType") + serum_preset._cbor_str("SerumPreset")
        + serum_preset._cbor_str("version") + b"\xfa" + struct.pack(">f", 4.0)
        + serum_preset._cbor_str("Arp0") + serum_preset._cbor_map_hdr(0)
    )
    zcomp = serum_preset._zstd_compress(cbor)
    body = struct.pack("<II", len(cbor), 2) + zcomp
    hdr = json.dumps({"fileType": "SerumPreset", "version": 4.0}).encode("utf-8")
    preset_file = serum_dir / "PN - Test Piano.SerumPreset"
    preset_file.write_bytes(b"XferJson\x00" + struct.pack("<Q", len(hdr)) + hdr + body)

    r = library.search("piano", kind="plugin")
    assert r["total"] == 1
    assert r["results"][0]["name"] == "PN - Test Piano"
    assert r["results"][0]["category"] == "Serum 2/Factory/Piano"

    converted = serum_preset.to_lynxpreset(preset_file, cache_dir=tmp_path / "cache")
    assert converted.exists() and converted.suffix == ".lynxpreset"
    txt = converted.read_text()
    assert "LYNX plugin preset 1\n" in txt
    assert "plugin = Serum 2\n" in txt
    state_line = [l for l in txt.splitlines() if l.startswith("state = ")][0]
    vc2 = base64.b64decode(state_line.split(" = ", 1)[1])
    assert vc2.startswith(b"VC2!") and b"<VST3PluginState><IComponent>" in vc2


def test_fl_generators_any_version_or_place(tmp_path, monkeypatch):
    # the folder LYNX's Browser found wins, whatever the FL version or install location (a trial too)
    gens = tmp_path / "FL Studio 2026.app/Contents/Resources/FL/Data/Patches/Plugin presets/Generators"
    gens.mkdir(parents=True)
    assert library.fl_generators([str(tmp_path / "Music"), str(gens)]) == gens
    # without FL Studio in the index or the Applications folders: none, and searching still works
    monkeypatch.setattr(library.Path, "home", lambda: tmp_path / "nohome")
    monkeypatch.setattr(library.Path, "glob", lambda self, pattern: iter(()))
    assert library.fl_generators([str(tmp_path / "Music")]) is None
