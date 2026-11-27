"""library.py without LYNX: the user's plugin presets are found and searchable."""
from lynx_share_mcp import library


def test_plugin_presets_found(tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_PROFILE_DIR", str(tmp_path))
    folder = tmp_path / "Presets" / "Plugins" / "Serum 2"
    folder.mkdir(parents=True)
    (folder / "Square Lead.lynxpreset").write_text("LYNX plugin preset 1\n")
    (folder / "notes.txt").write_text("not a preset")
    found = library.plugin_presets()
    assert [(e["name"], e["kind"], e["plugin"]) for e in found] == [("Square Lead", "plugin", "Serum 2")]
    r = library.search("serum lead", kind="plugin")
    assert r["total"] == 1 and r["results"][0]["sound"].endswith("Square Lead.lynxpreset")
    assert library.parse_sound(found[0]["sound"])[1] is None  # a path, no bank:program
