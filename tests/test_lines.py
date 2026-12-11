"""Tests for the yandere line bank, selector, config helpers and prompts.

The bank module is SDK-free, so this suite runs on Linux CI without a N.E.K.O
host.  It asserts structure and safety properties only, never exact line text.
"""

from __future__ import annotations

import random
import re
import sys
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import lines  # noqa: E402

HEATS = {15, 40, 65, 90}
TEXT_LIMITS = {"zh": (8, 40), "ja": (10, 50), "en": (15, 120)}
BANNED_TEXT = (
    "主人", "user", "master", "MASTER_NAME", "LANLAN_NAME", "哥哥",
    "杀", "死", "自残", "自杀", "监禁", "绑架", "威胁", "诅咒", "报复",
    "性", "色情", "床", "脱", "毒", "药", "打断", "埋", "囚", "锁", "捆",
    "黑进", "定位", "摄像头", "枪", "刀", "割", "受伤", "一起死",
    "不许和朋友", "退出群", "扔了手机", "不吃饭", "饿着",
)
BANNED_EN = re.compile(
    r"\b(kill|killed|die|dead|death|blood|bleed|hurt|threat|threaten|suicide|"
    r"knife|gun|poison|imprison|kidnap|torture|stab|shoot|strangle|choke|rape|sex|sexy)\b",
    re.IGNORECASE,
)


def _manifest() -> dict:
    return tomllib.loads((ROOT / "plugin.toml").read_text(encoding="utf-8"))


def test_vocabulary_and_tiers() -> None:
    assert lines.LANGUAGES == ("zh", "ja", "en")
    assert lines.MOODS == ("clingy", "jealous", "possessive", "watch", "sweet")
    assert lines.TIERS == (1, 2, 3, 4, 5)
    for tier in lines.TIERS:
        assert lines.TIER_LABELS[tier]
        assert lines.TIER_HINTS[tier]
        assert lines.TIER_PROMPTS[tier]
    for mood in lines.MOODS:
        assert lines.MOOD_LABELS[mood]
        assert lines.MOOD_HINTS[mood]


def test_bank_totals() -> None:
    counts = lines.counts()
    assert counts["total"] == 300
    assert counts["total"] == len(lines.LINES)
    assert counts["by_language"] == {"zh": 100, "ja": 100, "en": 100}
    assert counts["by_tier"] == {"1": 60, "2": 60, "3": 60, "4": 60, "5": 60}
    assert counts["by_mood"] == {mood: 60 for mood in lines.MOODS}
    for tier in lines.TIERS:
        for lang in lines.LANGUAGES:
            assert len([line for line in lines.LINES if line.tier == tier and line.lang == lang]) == 20


def test_bank_grid_is_complete() -> None:
    seen: set[tuple[int, str, str, int]] = set()
    for line in lines.LINES:
        key = (line.tier, line.lang, line.mood, line.heat)
        assert key not in seen, f"duplicate grid cell {key}"
        seen.add(key)
    expected = {
        (tier, lang, mood, heat)
        for tier in lines.TIERS
        for lang in lines.LANGUAGES
        for mood in lines.MOODS
        for heat in HEATS
    }
    assert seen == expected


def test_ids_are_stable_and_unique() -> None:
    ids: set[str] = set()
    for line in lines.LINES:
        pattern = rf"^y{line.lang}-t{line.tier}-{line.mood}-{line.heat}$"
        assert re.fullmatch(pattern, line.id), line.id
        assert line.id not in ids, f"duplicate id {line.id}"
        ids.add(line.id)
    assert len(ids) == 300


def test_text_quality_and_safety() -> None:
    for line in lines.LINES:
        text = line.text.strip()
        assert text, line.id
        assert "\n" not in text, line.id
        low, high = TEXT_LIMITS[line.lang]
        assert low <= len(text) <= high, (line.id, len(text))
        assert not text.startswith(("「", '"', "『")), line.id
        for banned in BANNED_TEXT:
            assert banned not in text, (line.id, banned)
            assert banned not in line.meaning, (line.id, banned)
        if line.lang == "en":
            assert not BANNED_EN.search(text), line.id
            assert not BANNED_EN.search(line.meaning), line.id
        if line.lang == "zh":
            assert line.meaning == "", line.id
        else:
            assert line.meaning.strip(), line.id
        assert line.tone.strip(), line.id


def test_texts_are_unique() -> None:
    normalized: dict[str, str] = {}
    for line in lines.LINES:
        key = re.sub(r"[\s\W_♡～…—·]+", "", line.text.lower())
        assert key, line.id
        assert key not in normalized, (line.id, normalized.get(key))
        normalized[key] = line.id


def test_selector_respects_language_tier_and_mood() -> None:
    selector = lines.YandereSelector(rng=random.Random(11))
    for tier in lines.TIERS:
        for lang in lines.LANGUAGES:
            for mood in lines.MOODS:
                line = selector.select(
                    language=lang, mood=mood, tier=tier, weight=50
                )
                assert line.tier == tier
                assert line.lang == lang
                assert line.mood == mood


def test_weight_maps_to_the_tier_heat_band() -> None:
    for tier in lines.TIERS:
        low = lines.YandereSelector(rng=random.Random(1)).select(
            language="zh", mood="clingy", tier=tier, weight=0
        )
        high = lines.YandereSelector(rng=random.Random(2)).select(
            language="zh", mood="clingy", tier=tier, weight=100
        )
        middle = lines.YandereSelector(rng=random.Random(3)).select(
            language="zh", mood="clingy", tier=tier, weight=50
        )
        assert low.heat == 15, tier
        assert high.heat == 90, tier
        assert middle.heat in {40, 65}, tier


def test_selector_avoids_immediate_repeats() -> None:
    selector = lines.YandereSelector(rng=random.Random(4), recent_limit=12)
    ids = [
        selector.select(language="zh", mood="sweet", tier=3, weight=50).id
        for _ in range(4)
    ]
    assert len(set(ids)) == 4, ids
    assert len(selector.recent_ids) <= 12


def test_bundle_keeps_one_language_and_returns_count() -> None:
    selector = lines.YandereSelector(rng=random.Random(5))
    bundle = selector.select_bundle(
        language="ja", mood="jealous", tier=4, weight=70, count=3
    )
    assert len(bundle) == 3
    assert {line.lang for line in bundle} == {"ja"}
    assert len({line.id for line in bundle}) == 3


def test_mix_bundle_uses_several_languages() -> None:
    selector = lines.YandereSelector(rng=random.Random(6))
    bundle = selector.select_bundle(
        language="mix", mood="auto", tier=5, weight=80, count=3
    )
    assert len(bundle) == 3
    assert len({line.lang for line in bundle}) >= 2


def test_sample_lines_are_deterministic_and_pure() -> None:
    selector = lines.YandereSelector(rng=random.Random(7))
    before = selector.recent_ids
    first = lines.sample_lines(3, 60, language="zh", limit=5)
    second = lines.sample_lines(3, 60, language="zh", limit=5)
    assert [line.id for line in first] == [line.id for line in second]
    assert selector.recent_ids == before
    assert 1 <= len(first) <= 5
    assert all(line.tier == 3 and line.lang == "zh" for line in first)


def test_mixed_preview_uses_three_languages() -> None:
    sample = lines.sample_mixed(2, 50, limit=3)
    assert len(sample) == 3
    assert {line.lang for line in sample} == {"zh", "ja", "en"}


def test_normalize_helpers() -> None:
    assert lines.normalize_language("中文") == "zh"
    assert lines.normalize_language("日本語") == "ja"
    assert lines.normalize_language("English") == "en"
    assert lines.normalize_language("mix") == "mix"
    assert lines.normalize_language("", "ja") == "auto"
    assert lines.normalize_mood("吃醋") == "jealous"
    assert lines.normalize_mood("黏人") == "clingy"
    assert lines.normalize_mood("what", "auto") == "auto"
    assert lines.clamp_tier(9) == 5
    assert lines.clamp_tier("x", 2) == 2
    assert lines.clamp_weight(-5) == 0
    assert lines.clamp_weight(200) == 100
    assert lines.clamp_count(0) == 1
    assert lines.clamp_count(99) == 10
    assert lines.clamp_pause(0) == 1
    assert lines.clamp_pause(9999) == 720
    assert lines.infer_mood("你刚才在看谁") == "jealous"
    assert lines.infer_mood("") == "auto"


def test_normalize_config_clamps_and_defaults() -> None:
    cfg = lines.normalize_config({})
    assert cfg == lines.DEFAULT_CONFIG
    cfg = lines.normalize_config({
        "default_tier": 99,
        "tier1_weight": -10,
        "tier5_weight": 999,
        "default_language": "auto",
        "line_count": 999,
        "auto_yandere": "yes",
        "auto_interval_minutes": 999,
        "auto_max_per_session": 0,
        "auto_mood": "吃醋",
        "follow_host_proactive": 0,
        "proactive_delivery": "bad",
        "quiet_hours": " 23:00-08:00 ",
        "pause_minutes": 9999,
        "include_translation": "no",
    })
    assert cfg["default_tier"] == 5
    assert cfg["tier1_weight"] == 0
    assert cfg["tier5_weight"] == 100
    assert cfg["default_language"] == "zh"
    assert cfg["line_count"] == 10
    assert cfg["auto_yandere"] is True
    assert cfg["auto_interval_minutes"] == 180
    assert cfg["auto_max_per_session"] == 1
    assert cfg["auto_mood"] == "jealous"
    assert cfg["follow_host_proactive"] is False
    assert cfg["proactive_delivery"] == "join"
    assert cfg["quiet_hours"] == "23:00-08:00"
    assert cfg["pause_minutes"] == 720
    assert cfg["include_translation"] is False


def test_config_defaults_match_manifest_business_table() -> None:
    table = _manifest()["yandere"]
    assert set(table) == set(lines.DEFAULT_CONFIG)
    for key, value in lines.DEFAULT_CONFIG.items():
        assert table[key] == value, key


def test_tier_weights_helper() -> None:
    cfg = lines.normalize_config({"tier3_weight": 77})
    weights = lines.tier_weights(cfg)
    assert weights == {1: 40, 2: 50, 3: 77, 4: 70, 5: 80}
    assert lines.tier_weight_key(3) == "tier3_weight"


def test_weight_bands() -> None:
    assert lines.weight_band(0) == 1
    assert lines.weight_band(24) == 1
    assert lines.weight_band(25) == 2
    assert lines.weight_band(49) == 2
    assert lines.weight_band(50) == 3
    assert lines.weight_band(74) == 3
    assert lines.weight_band(75) == 4
    assert lines.weight_band(100) == 4
    for value in (0, 25, 50, 75, 100):
        assert lines.weight_band_label(value)
    for value in (0, 25, 50, 75, 100):
        assert lines.weight_clause(value)


def test_quiet_hours() -> None:
    assert lines.in_quiet_hours(datetime(2026, 1, 1, 23, 30), "23:00-08:00")
    assert lines.in_quiet_hours(datetime(2026, 1, 1, 3, 0), "23:00-08:00")
    assert not lines.in_quiet_hours(datetime(2026, 1, 1, 12, 0), "23:00-08:00")
    assert lines.in_quiet_hours(datetime(2026, 1, 1, 13, 0), "12:00-14:00")
    assert not lines.in_quiet_hours(datetime(2026, 1, 1, 14, 0), "12:00-14:00")
    assert not lines.in_quiet_hours(datetime(2026, 1, 1, 23, 0), "")
    assert not lines.in_quiet_hours(datetime(2026, 1, 1, 23, 0), "bad")


def test_effective_auto_interval() -> None:
    assert lines.effective_auto_interval_seconds(10) == 600
    assert lines.effective_auto_interval_seconds(1) == 300
    assert lines.effective_auto_interval_seconds(0, host_interval_seconds=120, follow_host=True) == 300
    assert lines.effective_auto_interval_seconds(0, host_interval_seconds=1800, follow_host=True) == 1800
    assert lines.effective_auto_interval_seconds(0, follow_host=False) == 1200


def test_delivery_prompt_contains_boundaries_and_the_line() -> None:
    line = lines.LINES[0]
    prompt = lines.delivery_prompt(line, tier=line.tier, weight=60)
    assert "{MASTER_NAME}" in prompt
    assert lines.YANDERE_RULES in prompt
    assert line.text in prompt
    assert lines.TIER_LABELS[line.tier] in prompt
    assert "60%" in prompt
    assert "语言要求" in prompt

    extra = lines.LINES[1]
    bundle_prompt = lines.delivery_prompt(line, tier=line.tier, weight=50, extra=(extra,))
    assert line.text in bundle_prompt
    assert extra.text in bundle_prompt
    assert lines.YANDERE_RULES in bundle_prompt
    assert "{MASTER_NAME}" in bundle_prompt


def test_payload_shape() -> None:
    line = next(item for item in lines.LINES if item.lang == "ja")
    payload = lines.as_payload(line, include_translation=True)
    assert payload["line_id"] == line.id
    assert payload["language"] == "ja"
    assert payload["language_name"] == "日语"
    assert payload["tier"] == line.tier
    assert payload["mood"] == line.mood
    assert payload["heat"] == line.heat
    assert payload["text"] == line.text
    assert payload["translation_zh"] == line.meaning
    stripped = lines.as_payload(line, include_translation=False)
    assert "translation_zh" not in stripped


def test_library_summary_filters() -> None:
    data = lines.library_summary()
    assert data["total"] == 300
    assert len(data["samples"]) <= 4

    japanese = lines.library_summary(language="ja")
    assert japanese["filtered"] == 100

    top = lines.library_summary(tier=5)
    assert top["filtered"] == 60

    watch = lines.library_summary(mood="watch")
    assert watch["filtered"] == 60

    combo = lines.library_summary(language="en", tier=4, mood="sweet")
    assert combo["filtered"] == 4
    assert all(sample["language"] == "en" for sample in combo["samples"])


def test_iter_lines() -> None:
    assert len(list(lines.iter_lines(language="zh"))) == 100
    assert len(list(lines.iter_lines(tier=3))) == 60
    assert len(list(lines.iter_lines(mood="possessive"))) == 60
    assert len(list(lines.iter_lines(language="en", tier=2, mood="clingy"))) == 4
