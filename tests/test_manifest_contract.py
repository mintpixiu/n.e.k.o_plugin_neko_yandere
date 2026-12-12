"""Market/package contract checks that run on Linux CI without a N.E.K.O host.

These are stdlib-only: they parse the manifest and the entry module as text/AST
instead of importing the SDK-bound facade.  The pure line bank is imported
directly because it has no host dependency.
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "plugin.toml"
ENTRY = ROOT / "__init__.py"
PANEL_ENTRY = ROOT / "ui" / "panel.tsx"
SCHEMA = ROOT / "config.schema.json"
# Mirrors plugin/core/ui_manifest.py PERMISSIONS in the N.E.K.O host.
ALLOWED_SURFACE_PERMISSIONS = {
    "state:read",
    "config:read",
    "config:write",
    "action:call",
    "document:parse",
    "logs:read",
    "runs:read",
}

ENTRY_IDS = (
    "yandere_now",
    "yandere_speak",
    "yandere_proactive",
    "yandere_preview",
    "yandere_library",
    "yandere_status",
    "yandere_mode",
    "yandere_set_mood",
    "yandere_set_tier",
    "yandere_set_weight",
    "yandere_set_language",
    "yandere_set_count",
    "yandere_stop",
)

UI_ACTION_IDS = (
    "yandere_speak",
    "yandere_preview",
    "yandere_library",
    "yandere_status",
    "yandere_mode",
    "yandere_set_tier",
    "yandere_set_weight",
    "yandere_set_language",
    "yandere_set_count",
    "yandere_stop",
)


def _manifest() -> dict:
    return tomllib.loads(MANIFEST.read_text(encoding="utf-8"))


def _decorated_ids(tree: ast.Module, decorator: str, keyword: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call):
                continue
            func = dec.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name != decorator:
                continue
            for kw in dec.keywords:
                if kw.arg == keyword and isinstance(kw.value, ast.Constant):
                    found.append(str(kw.value.value))
    return found


def test_manifest_is_market_ready() -> None:
    plugin = _manifest()["plugin"]
    assert plugin["id"] == "neko_yandere"
    assert re.fullmatch(r"[a-z][a-z0-9_]*", plugin["id"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", plugin["version"])
    assert plugin["type"] == "plugin"
    assert plugin["entry"] == "plugin.plugins.neko_yandere:NekoYanderePlugin"
    assert plugin["name"].strip()
    assert len(plugin["description"]) > 40
    for word in ("病娇", "档位", "进度条", "中文", "日语", "英语"):
        assert word in plugin["description"]
    assert plugin["keywords"] and all(isinstance(item, str) and item.strip() for item in plugin["keywords"])
    for keyword in ("病娇", "档位", "进度条", "中文", "日语", "英语"):
        assert keyword in plugin["keywords"]
    assert plugin["short_description"].strip()


def test_sdk_and_runtime_defaults() -> None:
    manifest = _manifest()
    sdk = manifest["plugin"]["sdk"]
    assert sdk["supported"] == ">=0.1.0,<0.3.0"
    assert sdk["recommended"] == ">=0.1.0,<0.2.0"
    runtime = manifest["plugin_runtime"]
    assert runtime["enabled"] is True
    assert runtime["auto_start"] is True
    assert 0 < runtime["timeout"] <= 300
    assert runtime["startup_failure"] in {"warn", "fail", "ignore"}

    # Starting the plugin must not start speaking on its own.
    yandere = manifest["yandere"]
    assert yandere["auto_yandere"] is False
    assert yandere["follow_host_proactive"] is True
    assert yandere["auto_interval_minutes"] == 0
    assert yandere["quiet_hours"]
    assert 1 <= yandere["default_tier"] <= 5
    assert yandere["default_language"] in {"zh", "ja", "en", "mix"}
    assert 1 <= yandere["line_count"] <= 10
    for tier in range(1, 6):
        value = yandere[f"tier{tier}_weight"]
        assert 0 <= value <= 100, tier


def test_required_entries_and_tool_exist_and_are_async() -> None:
    tree = ast.parse(ENTRY.read_text(encoding="utf-8"))
    classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
    assert "NekoYanderePlugin" in classes
    assert any(
        isinstance(node, ast.ClassDef)
        and node.name == "NekoYanderePlugin"
        and any(isinstance(dec, ast.Name) and dec.id == "neko_plugin" for dec in node.decorator_list)
        for node in tree.body
    )

    entry_ids = _decorated_ids(tree, "plugin_entry", "id")
    tool_names = _decorated_ids(tree, "llm_tool", "name")
    for required in ENTRY_IDS:
        assert required in entry_ids, required
    assert tool_names == ["neko_yandere"], tool_names
    assert len(entry_ids) == len(set(entry_ids)), "duplicate @plugin_entry ids"

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        is_entry = any(
            isinstance(dec, ast.Call)
            and getattr(dec.func, "id", getattr(dec.func, "attr", "")) == "plugin_entry"
            for dec in node.decorator_list
        )
        if is_entry:
            assert isinstance(node, ast.AsyncFunctionDef), f"{node.name} must be async"
        is_timer = any(
            isinstance(dec, ast.Call)
            and getattr(dec.func, "id", getattr(dec.func, "attr", "")) == "timer_interval"
            for dec in node.decorator_list
        )
        if is_timer:
            assert isinstance(node, ast.AsyncFunctionDef), f"{node.name} must be async"


def test_ui_actions_have_labels() -> None:
    tree = ast.parse(ENTRY.read_text(encoding="utf-8"))
    action_ids: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call):
                continue
            func = dec.func
            if not (isinstance(func, ast.Attribute) and func.attr == "action"):
                continue
            kwargs = {kw.arg: kw.value for kw in dec.keywords if kw.arg}
            assert "label" in kwargs, node.name
            action_id = kwargs.get("id")
            if isinstance(action_id, ast.Constant):
                action_ids.append(str(action_id.value))
    for action_id in UI_ACTION_IDS:
        assert action_id in action_ids, action_id


def test_locale_files_are_complete_and_consistent() -> None:
    i18n = _manifest()["plugin"]["i18n"]
    assert i18n["default_locale"] == "zh-CN"
    assert i18n["locales_dir"] == "i18n"
    required_panel_keys = {
        "panel.title",
        "panel.subtitle",
        "panel.boundary",
        "panel.tierCard",
        "panel.barsCard",
        "panel.barsHint",
        "panel.weight",
        "panel.weightBand.1",
        "panel.weightBand.2",
        "panel.weightBand.3",
        "panel.weightBand.4",
        "panel.active",
        "panel.previewCard",
        "panel.languageCard",
        "panel.languageHint",
        "panel.mixHint",
        "panel.countCard",
        "panel.countHint",
        "panel.countApply",
        "panel.autoCard",
        "panel.autoLabel",
        "panel.autoHint",
        "panel.autoOn",
        "panel.autoOff",
        "panel.stopCard",
        "panel.stopHint",
        "panel.stopLabel",
        "panel.resumeLabel",
        "panel.paused",
        "panel.minutesSuffix",
        "panel.appliedTier",
        "panel.appliedWeight",
        "panel.appliedLanguage",
        "panel.appliedCount",
        "panel.appliedAuto",
        "panel.appliedStop",
        "panel.appliedResume",
        "panel.failed",
        "panel.noAction",
        "panel.nextSample",
        "panel.noSample",
        "panel.refresh",
    }
    base: set[str] | None = None
    for locale in ("zh-CN", "en", "ja", "ko"):
        data = json.loads((ROOT / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))
        assert data["plugin.name"].strip()
        assert data["plugin.description"].strip()
        for level in range(1, 6):
            assert data[f"panel.tier.{level}"].strip(), (locale, level)
            assert data[f"panel.tier.{level}.hint"].strip(), (locale, level)
        assert required_panel_keys <= set(data), (locale, sorted(required_panel_keys - set(data)))
        for action_id in UI_ACTION_IDS:
            assert data[f"actions.{action_id}.label"].strip(), (locale, action_id)
        if base is None:
            base = set(data)
        else:
            assert set(data) == base, f"{locale} locale keys drifted"
    assert base is not None


def _surfaces(kind: str) -> list[dict]:
    ui = _manifest()["plugin"].get("ui") or {}
    items = ui.get(kind) or []
    return [dict(item) for item in items if isinstance(item, dict)]


def test_hosted_panel_is_declared_and_matches_the_host_contract() -> None:
    ui = _manifest()["plugin"]["ui"]
    assert ui["enabled"] is True
    panels = _surfaces("panel")
    assert panels, "the control panel must be declared as [[plugin.ui.panel]]"
    panel = panels[0]
    assert panel["id"] == "yandere_level"
    assert panel["entry"] == "ui/panel.tsx"
    assert panel["context"] == "yandere_panel"
    permissions = set(panel.get("permissions") or [])
    assert permissions <= ALLOWED_SURFACE_PERMISSIONS, permissions
    assert {"state:read", "action:call"} <= permissions
    assert PANEL_ENTRY.is_file(), "ui/panel.tsx must exist next to plugin.toml"


def test_panel_tsx_respects_the_hosted_runtime_rules() -> None:
    source = PANEL_ENTRY.read_text(encoding="utf-8")
    assert "export default function" in source
    assert "@neko/plugin-ui" in source
    # Hosted TSX runs in an isolated iframe with a lightweight renderer.
    for banned in (
        "dangerouslySetInnerHTML",
        "localStorage",
        "sessionStorage",
        "window.confirm",
        "window.alert",
        "document.",
        "import(",
    ):
        assert banned not in source, f"hosted TSX must not use {banned}"
    # Five tiers, each with its own 0-100 slider.
    assert "Slider" in source
    assert "SegmentedControl" in source
    assert "min={0}" in source and "max={100}" in source
    assert "tiers.map(" in source
    assert "changeWeight(" in source
    # Every panel action is wired.
    for action_id in (
        "yandere_set_tier",
        "yandere_set_weight",
        "yandere_set_language",
        "yandere_set_count",
        "yandere_mode",
        "yandere_stop",
    ):
        assert action_id in source, action_id
    assert "props.api.call(" in source
    assert "props.api.refresh(" in source
    # The runtime checker rejects a bare `api.` token: always write props.api.*.
    assert re.search(r"(?<![\w.])api\.", source) is None
    # Only the host UI kit may be imported (plus relative files, which we do not use).
    assert "from \"./" not in source
    for specifier in re.findall(r'from\s+"([^"]+)"', source):
        assert specifier == "@neko/plugin-ui", specifier


def test_panel_context_and_actions_are_wired_to_the_manifest() -> None:
    tree = ast.parse(ENTRY.read_text(encoding="utf-8"))
    panel = _surfaces("panel")[0]
    assert panel["context"] in _decorated_ids(tree, "context", "id"), "missing @ui.context provider"
    action_ids = set(_decorated_ids(tree, "action", "id"))
    entry_ids = set(_decorated_ids(tree, "plugin_entry", "id"))
    for action_id in UI_ACTION_IDS:
        assert action_id in action_ids, action_id
        assert action_id in entry_ids, action_id
    # The per-tier bar and the tier switch drive the same config keys.
    assert "yandere_set_weight" in ENTRY.read_text(encoding="utf-8")


def test_config_schema_covers_every_manifest_key() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert schema["type"] == "object"
    yandere = schema["properties"]["yandere"]
    assert yandere["type"] == "object"
    schema_keys = set(yandere["properties"])
    manifest_keys = set(_manifest()["yandere"])
    assert schema_keys == manifest_keys, (
        f"schema-only={sorted(schema_keys - manifest_keys)} "
        f"manifest-only={sorted(manifest_keys - schema_keys)}"
    )
    defaults = _manifest()["yandere"]
    for key, prop in yandere["properties"].items():
        assert prop.get("title"), f"{key} has no title"
        assert prop.get("description"), f"{key} has no description"
        assert prop.get("type") in {"string", "number", "integer", "boolean", "object", "array"}, key
        assert prop.get("default") == defaults[key], f"{key} default drifted from plugin.toml"
        assert prop.get("x-title-i18n"), f"{key} has no x-title-i18n"
        assert prop.get("x-description-i18n"), f"{key} has no x-description-i18n"
        for locale in ("zh-CN", "en", "ja", "ko"):
            assert prop["x-title-i18n"].get(locale), (key, locale)
            assert prop["x-description-i18n"].get(locale), (key, locale)
    # Enum and range declarations must match the implementation's clamps.
    props = yandere["properties"]
    assert props["default_language"]["enum"] == ["zh", "ja", "en", "mix"]
    assert props["proactive_delivery"]["enum"] == ["join", "separate"]
    assert props["auto_mood"]["enum"] == [
        "auto", "clingy", "jealous", "possessive", "watch", "sweet", "abandon",
    ]
    for tier in range(1, 6):
        prop = props[f"tier{tier}_weight"]
        assert prop["minimum"] == 0 and prop["maximum"] == 100


def test_no_requirements_or_vendor_or_external_network_dependencies() -> None:
    assert not (ROOT / "requirements.txt").exists()
    assert not (ROOT / "vendor").exists()
    external_modules = {"requests", "aiohttp", "httpx", "socket", "http.client"}
    for filename in ("__init__.py", "lines.py"):
        tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in external_modules, (filename, alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in external_modules, (filename, node.module)
    # host_proactive.py may use urllib, but only for the literal loopback host.
    host_text = (ROOT / "host_proactive.py").read_text(encoding="utf-8")
    assert "http://127.0.0.1:48911" in host_text
    assert "https://" not in host_text


def test_tool_and_entry_result_contract() -> None:
    text = ENTRY.read_text(encoding="utf-8")
    assert "is_error" in text and "error" in text
    # push_message keeps the documented shape; proactive lines can either start
    # their own turn ("respond") or join the host's next turn ("read").
    assert "ai_behavior=" in text
    assert '"respond"' in text and '"read"' in text
    assert "visibility=[]" in text
    assert "Ok(" in text and "Err(SdkError" in text
    # The bank itself must carry all three languages.
    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import lines

    assert set(lines.LANGUAGES) == {"zh", "ja", "en"}
    assert all(count > 0 for count in lines.counts()["by_language"].values())
    assert set(lines.MOODS) == {"clingy", "jealous", "possessive", "watch", "sweet", "abandon"}
    assert lines.counts()["total"] == 360


def test_sdk_permissions_are_declared() -> None:
    manifest = _manifest()
    permissions = manifest.get("permissions") or {}
    require = permissions.get("require") or {}
    assert "plugin_sdk.main_agent.messages:push" in require
    assert "system.network:connect" in require
    assert not (permissions.get("ask") or {}), "every capability is a hard requirement"
    for capability, entry in require.items():
        assert isinstance(entry, dict), capability
        reason = entry.get("reason")
        assert reason, capability
        if isinstance(reason, dict):
            assert reason.get("zh-CN"), capability
        # `require` entries take no background key (only `ask` may).
        assert "background" not in entry, capability
    network = require["system.network:connect"]
    assert network.get("hosts") == ["127.0.0.1:48911"]
    assert "https://" not in json.dumps(network)


def test_version_matches_pyproject() -> None:
    manifest_version = _manifest()["plugin"]["version"]
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == manifest_version
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert manifest_version in readme


def test_docs_and_guide_exist() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "guide.md").read_text(encoding="utf-8")
    for text in (readme, guide):
        assert "病娇" in text
        assert "档位" in text
    assert "## 安装" in readme or "## Install" in readme
    assert "安全" in guide or "边界" in guide
