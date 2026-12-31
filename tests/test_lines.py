"""Tests for the yandere line bank, selector, config helpers and prompts.

The bank module is SDK-free, so this suite runs on Linux CI without a N.E.K.O
host.  It asserts structure and safety properties only, never exact line text.
"""

from __future__ import annotations

import random
import re
import tomllib
from datetime import datetime
from pathlib import Path

import lines

ROOT = Path(__file__).resolve().parents[1]

HEATS = {15, 40, 65, 90}
TEXT_LIMITS = {"zh": (8, 60), "ja": (12, 70), "en": (15, 160)}
BANNED_TEXT = (
    "主人", "user", "master", "MASTER_NAME", "LANLAN_NAME", "哥哥",
    "杀", "死", "自残", "自杀", "监禁", "绑架", "威胁", "诅咒", "报复",
    "性", "色情", "上床", "床戏", "脱", "毒", "药", "打断", "活埋", "埋葬", "囚", "锁", "捆",
    "黑进", "定位", "摄像头", "枪", "刀", "割", "受伤", "一起死",
    "不许和朋友", "退出群", "扔了手机", "不吃饭", "饿着",
)
BANNED_EN = re.compile(
    r"\b(kill|killed|die|dead|death|blood|bleed|hurt|threat|threaten|suicide|"
    r"knife|gun|poison|imprison|kidnap|torture|stab|shoot|strangle|choke|rape|sex|sexy)\b",
    re.IGNORECASE,
)

# Broad markers: a line must contain at least one of its own tier's markers so
# the five tiers stay audibly different.
TIER_SIGNATURES = {
    2: {
        "zh": ("吃醋", "醋", "刚才", "谁", "手机", "别人", "回得慢", "不理", "哄", "委屈", "赌气", "哼", "酸", "在意"),
        "ja": ("ねぇ", "誰", "さっき", "嫉妬", "返事", "スマホ", "ずるい", "ヤキモチ"),
        "en": ("jealous", "someone", "who", "reply", "phone", "ignored", "sulk", "why", "upset"),
    },
    3: {
        "zh": ("只准", "不许", "我的", "看着我", "哪里", "跑掉", "陪着", "记住", "时间", "注意力", "乖", "命令", "规矩"),
        "ja": ("私だけ", "見て", "どこにも", "行かないで", "そばに", "言うこと", "覚えて", "時間"),
        "en": ("only me", "look at me", "mine", "don't run", "stay", "listen", "remember", "time"),
    },
    4: {
        "zh": ("安静", "数", "影子", "镜子", "练习", "睡着", "耳边", "记得", "记下来", "本子", "呼吸", "停顿", "笑", "声音", "眼睛"),
        "ja": ("静か", "数え", "鏡", "影", "練習", "眠っ", "耳元", "覚え", "笑っ", "声"),
        "en": ("quiet", "counted", "count", "mirror", "shadow", "practice", "asleep", "whisper", "remember", "smile", "voice"),
    },
    5: {
        "zh": ("选项", "游戏", "规则", "陷阱", "算好", "算准", "算过", "算计", "故意", "早就", "离不开", "走不掉", "赢了", "输了", "赢", "输", "攻略", "存档", "读档", "结局", "玩家", "剧情", "计划", "设计", "安排", "骗", "疯", "腹黑", "把戏", "圈套", "上钩", "猎物", "掌控", "剧本", "猜中"),
        "ja": ("選択肢", "ゲーム", "ルール", "罠", "計算", "わざと", "最初から", "離れられない", "逃げられない", "勝ち", "負け", "攻略", "セーブ", "ロード", "結末", "プレイヤー", "脚本", "計画", "仕掛け", "狂気", "狂", "腹黒", "騙す", "獲物", "支配", "演出", "予想通り"),
        "en": ("option", "game", "rule", "trap", "calculated", "planned", "deliberately", "from the start", "can't leave", "won't leave", "can't escape", "win", "lose", "winning", "losing", "guide", "save", "load", "ending", "player", "script", "scheme", "plan", "control", "unhinged", "crazy", "trick", "bait", "hooked", "prey", "guessed", "exactly as planned"),
    },
}

# Narrow markers that must NEVER leak into a lower tier.  These are the words
# that make a tier recognisable, so a tier-1 line must not contain any of tiers
# 2-5's exclusive markers, and so on.
TIER_EXCLUSIVE = {
    2: {
        "zh": ("吃醋", "刚才", "谁", "手机", "别人", "回得慢", "委屈", "赌气"),
        "ja": ("嫉妬", "ヤキモチ", "さっき", "誰", "スマホ", "返事", "ずるい"),
        "en": ("jealous", "someone", "who", "reply", "phone", "ignored", "sulk"),
    },
    3: {
        "zh": ("只准", "不许", "看着我", "哪里都", "跑掉", "命令", "规矩"),
        "ja": ("私だけ", "どこにも", "言うこと聞いて", "逃げちゃ"),
        "en": ("only me", "look at me", "mine", "don't run", "listen to me"),
    },
    4: {
        "zh": ("数", "影子", "镜子", "练习", "睡着", "耳边", "记下来", "本子", "停顿"),
        "ja": ("数え", "鏡", "影", "練習", "眠っ", "耳元", "記録"),
        "en": ("counted", "count", "mirror", "shadow", "practice", "asleep", "whisper"),
    },
    5: {
        "zh": ("选项", "游戏", "规则", "陷阱", "算好", "算准", "算过", "算计", "故意", "早就", "离不开", "走不掉", "赢了", "输了", "赢", "输", "攻略", "存档", "读档", "结局", "玩家", "剧情", "计划", "设计", "安排", "骗", "疯", "腹黑", "把戏", "圈套", "上钩", "猎物", "掌控", "剧本", "猜中"),
        "ja": ("選択肢", "ゲーム", "ルール", "罠", "計算", "わざと", "最初から", "離れられない", "逃げられない", "勝ち", "負け", "攻略", "セーブ", "ロード", "結末", "プレイヤー", "脚本", "計画", "仕掛け", "狂気", "狂", "腹黒", "騙す", "獲物", "支配", "演出", "予想通り"),
        "en": ("option", "game", "trap", "calculated", "planned", "deliberately", "from the start", "can't leave", "won't leave", "can't escape", "win", "winning", "losing", "guide", "load", "ending", "player", "script", "scheme", "plan", "control", "unhinged", "crazy", "trick", "bait", "hooked", "prey", "guessed", "exactly as planned"),
    },
}


def _manifest() -> dict:
    return tomllib.loads((ROOT / "plugin.toml").read_text(encoding="utf-8"))


def test_vocabulary_and_tiers() -> None:
    assert lines.LANGUAGES == ("zh", "ja", "en")
    assert lines.MOODS == ("clingy", "jealous", "possessive", "watch", "sweet", "abandon")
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
    assert counts["total"] == 408
    assert counts["total"] == len(lines.LINES)
    assert counts["by_language"] == {"zh": 136, "ja": 136, "en": 136}
    assert counts["by_tier"] == {"1": 72, "2": 72, "3": 72, "4": 72, "5": 120}
    assert counts["by_mood"] == {
        "clingy": 60,
        "jealous": 60,
        "possessive": 84,
        "watch": 60,
        "sweet": 60,
        "abandon": 84,
    }
    for tier in lines.TIERS:
        for lang in lines.LANGUAGES:
            expected = 40 if tier == 5 else 24
            assert len([line for line in lines.LINES if line.tier == tier and line.lang == lang]) == expected


def test_bank_grid_is_complete() -> None:
    from collections import Counter

    counts = Counter((line.tier, line.lang, line.mood, line.heat) for line in lines.LINES)
    expected = {
        (tier, lang, mood, heat)
        for tier in lines.TIERS
        for lang in lines.LANGUAGES
        for mood in lines.MOODS
        for heat in HEATS
    }
    assert set(counts) == expected
    for key, count in counts.items():
        tier, _lang, mood, _heat = key
        if tier == 5 and mood in {"possessive", "abandon"}:
            # MAX possessive/abandon carry 3 lines per cell (1 base + 2 extra).
            assert count == 3, key
        else:
            assert count == 1, key


def test_ids_are_stable_and_unique() -> None:
    ids: set[str] = set()
    for line in lines.LINES:
        pattern = rf"^y{line.lang}-t{line.tier}-{line.mood}-{line.heat}(?:-\d+)?$"
        assert re.fullmatch(pattern, line.id), line.id
        assert line.id not in ids, f"duplicate id {line.id}"
        ids.add(line.id)
    assert len(ids) == 408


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


def test_selector_rotates_instead_of_random_repeats() -> None:
    # tier 1 abandon has 4 zh lines: the first four picks must be distinct and
    # the fifth wraps to the least-recently-used line (the first one).
    small = lines.YandereSelector(rng=random.Random(21))
    ids = [small.select(language="zh", mood="abandon", tier=1, weight=100).id for _ in range(5)]
    assert len(set(ids[:4])) == 4, ids
    assert ids[4] == ids[0], ids

    # MAX abandon has 12 zh lines: a full cycle must use all 12 before repeating.
    big = lines.YandereSelector(rng=random.Random(22))
    ids = [big.select(language="zh", mood="abandon", tier=5, weight=100).id for _ in range(13)]
    assert len(set(ids[:12])) == 12, ids
    assert ids[12] == ids[0], ids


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
    assert lines.infer_mood("控制欲强一点") == "possessive"
    assert lines.infer_mood("把我占为己有") == "possessive"
    assert lines.infer_mood("我要走了") == "abandon"
    assert lines.normalize_mood("控制欲") == "possessive"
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


def _has_marker(line, marker: str) -> bool:
    """English markers are matched case-insensitively; CJK is exact."""

    if line.lang == "en":
        return marker.lower() in line.text.lower()
    return marker in line.text


def test_tiers_are_clearly_differentiated() -> None:
    """Each line must carry its own tier's signature and must not borrow a
    higher tier's exclusive markers: 1 甜 → 2 酸 → 3 命令占有 → 4 黑化 → 5 病态。"""

    for line in lines.LINES:
        for required_tier in range(2, 6):
            if line.tier == required_tier:
                markers = TIER_SIGNATURES[required_tier][line.lang]
                assert any(_has_marker(line, marker) for marker in markers), (
                    line.id,
                    f"missing tier-{required_tier} signature",
                )
        for higher in range(line.tier + 1, 6):
            for marker in TIER_EXCLUSIVE.get(higher, {}).get(line.lang, ()):
                assert not _has_marker(line, marker), (line.id, f"tier-{higher} marker {marker!r} leaked")


def test_tier_one_stays_normal() -> None:
    tier_one = [line for line in lines.LINES if line.tier == 1]
    assert len(tier_one) == 72
    for line in tier_one:
        for higher in range(2, 6):
            for marker in TIER_EXCLUSIVE[higher][line.lang]:
                assert not _has_marker(line, marker), (line.id, higher, marker)


def test_tier_five_is_unhinged_and_scheming() -> None:
    tier_five = [line for line in lines.LINES if line.tier == 5]
    assert len(tier_five) == 120
    # The strongest band (heat 90) must all carry the MAX-tier (疯批腹黑) signature.
    top = [line for line in tier_five if line.heat == 90]
    assert len(top) == 30
    for line in top:
        markers = TIER_SIGNATURES[5][line.lang]
        assert any(_has_marker(line, marker) for marker in markers), line.id
    # MAX must not collapse back into clingy begging or generic cute endings.
    for line in tier_five:
        if line.lang == "zh":
            for weak in ("求求你", "好不好嘛", "我不吵你", "别丢下我"):
                assert weak not in line.text, (line.id, weak)
    cute_endings = sum(1 for line in tier_five if line.lang == "zh" and ("喵" in line.text or "nya" in line.text.lower()))
    assert cute_endings <= 5, cute_endings


def test_delivery_prompt_contains_boundaries_and_the_line() -> None:
    line = lines.LINES[0]
    prompt = lines.delivery_prompt(line, tier=line.tier, weight=60)
    assert "{MASTER_NAME}" in prompt
    assert lines.YANDERE_RULES in prompt
    assert line.text in prompt
    assert lines.TIER_LABELS[line.tier] in prompt
    assert "60%" in prompt
    assert "语言要求" in prompt
    assert "表演方式" in prompt
    assert "病态" in lines.YANDERE_RULES
    assert "不要重复你上一轮说过的句子" in prompt

    top = next(item for item in lines.LINES if item.tier == 5 and item.heat == 90 and item.lang == "zh")
    top_prompt = lines.delivery_prompt(top, tier=5, weight=100)
    assert "疯批腹黑" in top_prompt
    assert "选项" in top_prompt or "游戏" in top_prompt
    assert "不哀求" in top_prompt
    assert "档位内拉满" in top_prompt

    extra = lines.LINES[1]
    bundle_prompt = lines.delivery_prompt(line, tier=line.tier, weight=50, extra=(extra,))
    assert line.text in bundle_prompt
    assert extra.text in bundle_prompt
    assert lines.YANDERE_RULES in bundle_prompt
    assert "{MASTER_NAME}" in bundle_prompt


def test_possessive_prompt_emphasises_control_and_devotion() -> None:
    line = next(item for item in lines.LINES if item.tier == 5 and item.mood == "possessive")
    prompt = lines.delivery_prompt(line, tier=5, weight=100)
    assert "占有与控制" in prompt
    assert "占为己有" in prompt
    assert "深爱到发疯" in prompt
    assert "不威胁" in prompt
    assert "不要重复你上一轮说过的句子" in prompt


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
    assert data["total"] == 408
    assert len(data["samples"]) <= 4

    japanese = lines.library_summary(language="ja")
    assert japanese["filtered"] == 136

    top = lines.library_summary(tier=5)
    assert top["filtered"] == 120

    watch = lines.library_summary(mood="watch")
    assert watch["filtered"] == 60

    possessive = lines.library_summary(mood="possessive")
    assert possessive["filtered"] == 84

    abandon = lines.library_summary(mood="abandon")
    assert abandon["filtered"] == 84

    combo = lines.library_summary(language="en", tier=4, mood="sweet")
    assert combo["filtered"] == 4
    assert all(sample["language"] == "en" for sample in combo["samples"])


def test_iter_lines() -> None:
    assert len(list(lines.iter_lines(language="zh"))) == 136
    assert len(list(lines.iter_lines(tier=3))) == 72
    assert len(list(lines.iter_lines(mood="possessive"))) == 84
    assert len(list(lines.iter_lines(mood="abandon"))) == 84
    assert len(list(lines.iter_lines(language="en", tier=2, mood="clingy"))) == 4


def test_abandon_mood_is_fully_authored() -> None:
    assert "abandon" in lines.MOODS
    assert lines.MOOD_LABELS["abandon"]
    abandon = [line for line in lines.LINES if line.mood == "abandon"]
    assert len(abandon) == 84
    for tier in lines.TIERS:
        for lang in lines.LANGUAGES:
            cell = [line for line in abandon if line.tier == tier and line.lang == lang]
            if tier == 5:
                assert len(cell) == 12, (tier, lang)
                for heat in HEATS:
                    assert sum(1 for line in cell if line.heat == heat) == 3, (tier, lang, heat)
            else:
                assert sorted(line.heat for line in cell) == sorted(HEATS)
    for line in abandon:
        for higher in range(line.tier + 1, 6):
            for marker in TIER_EXCLUSIVE[higher][line.lang]:
                assert not _has_marker(line, marker), (line.id, higher, marker)


def test_abandon_prompt_adds_panic_direction() -> None:
    line = next(item for item in lines.LINES if item.mood == "abandon" and item.tier == 4)
    prompt = lines.delivery_prompt(line, tier=4, weight=90, panic=0)
    assert "被抛弃" in prompt
    assert "挽留" in prompt
    panicked = lines.delivery_prompt(line, tier=4, weight=90, panic=4)
    assert "失控度很高" in panicked
    assert "自伤" in panicked  # the boundary is spelled out explicitly
