from pathlib import Path


def test_plugin_manifest_exists() -> None:
    root = Path(__file__).resolve().parents[1]
    manifest = root / "plugin.toml"
    assert manifest.is_file()
    text = manifest.read_text(encoding="utf-8")
    assert 'id = "neko_yandere"' in text
    assert 'entry = "plugin.plugins.neko_yandere:NekoYanderePlugin"' in text


def test_entry_module_exists() -> None:
    root = Path(__file__).resolve().parents[1]
    assert (root / "__init__.py").is_file()
    assert (root / "lines.py").is_file()
    assert (root / "docs" / "guide.md").is_file()
    assert (root / "ui" / "panel.tsx").is_file()
    assert (root / "config.schema.json").is_file()
    assert (root / "content" / "tier1.json").is_file()
    assert (root / "content" / "tier5.json").is_file()
