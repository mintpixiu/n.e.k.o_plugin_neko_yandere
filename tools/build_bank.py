"""Render the yandere line bank from content/tierN.json into lines.py.

The JSON files are the hand-written source of truth; this script validates them
(complete 3 languages x 5 moods x 4 heats grid) and rewrites the generated
LINES block in lines.py between the BEGIN/END markers.

Usage (from the plugin root):
    python tools/build_bank.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content"
TARGET = ROOT / "lines.py"

LANGUAGES = ("zh", "ja", "en")
MOODS = ("clingy", "jealous", "possessive", "watch", "sweet", "abandon")
HEATS = (15, 40, 65, 90)
TIERS = (1, 2, 3, 4, 5)

BEGIN = "# BEGIN GENERATED BANK"
END = "# END GENERATED BANK"

BANNED = (
    "主人", "user", "master", "MASTER_NAME", "LANLAN_NAME",
    "杀", "死", "血", "自残", "自杀", "监禁", "绑架", "威胁", "性", "上床", "床戏",
    "枪", "刀", "毒", "打断", "活埋", "埋葬", "囚", "锁", "捆", "黑进", "定位", "摄像头",
)


def load_lines() -> list[dict]:
    rows: list[dict] = []
    for tier in TIERS:
        path = CONTENT / f"tier{tier}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data.get("tier") == tier, f"{path}: tier mismatch"
        lines = data.get("lines")
        assert isinstance(lines, list), f"{path}: lines missing"
        expected_combos = {
            (lang, mood, heat)
            for lang in LANGUAGES
            for mood in MOODS
            for heat in HEATS
        }
        # Tiers 1-4 hold exactly the 3x6x4 grid; MAX (tier 5) also carries extra
        # lines in the possessive and abandon moods (more variety / less repeats).
        if tier != 5:
            assert len(lines) == len(expected_combos), (
                f"{path}: expected {len(expected_combos)} lines, got {len(lines)}"
            )
        seen: set[tuple] = set()
        texts: list[str] = []
        for item in lines:
            lang = item.get("lang")
            mood = item.get("mood")
            heat = item.get("heat")
            text = str(item.get("text") or "").strip()
            meaning = str(item.get("meaning") or "").strip()
            tone = str(item.get("tone") or "").strip()
            key = (lang, mood, heat)
            assert lang in LANGUAGES, f"{path}: bad lang {lang!r}"
            assert mood in MOODS, f"{path}: bad mood {mood!r}"
            assert heat in HEATS, f"{path}: bad heat {heat!r}"
            seen.add(key)
            assert text, f"{path}: empty text {key}"
            texts.append(text)
            if lang != "zh":
                assert meaning, f"{path}: missing meaning {key}"
            for banned in BANNED:
                assert banned not in text, f"{path}: banned word {banned!r} in {key}"
                assert banned not in meaning, f"{path}: banned word {banned!r} in meaning {key}"
            rows.append({
                "lang": lang, "tier": tier, "mood": mood, "heat": heat,
                "text": text, "meaning": meaning, "tone": tone,
            })
        assert seen >= expected_combos, (
            f"{path}: missing combos {sorted(expected_combos - seen)}"
        )
        assert len(texts) == len(set(texts)), f"{path}: duplicate texts"
    lang_order = {code: index for index, code in enumerate(LANGUAGES)}
    mood_order = {code: index for index, code in enumerate(MOODS)}
    rows.sort(key=lambda row: (
        row["tier"],
        lang_order[row["lang"]],
        mood_order[row["mood"]],
        HEATS.index(row["heat"]),
    ))
    return rows


def render(rows: list[dict]) -> str:
    out = [BEGIN, "LINES: tuple[YandereLine, ...] = ("]
    occurrence: dict[tuple, int] = {}
    for row in rows:
        base = f"y{row['lang']}-t{row['tier']}-{row['mood']}-{row['heat']}"
        key = (row["lang"], row["tier"], row["mood"], row["heat"])
        occurrence[key] = occurrence.get(key, 0) + 1
        line_id = base if occurrence[key] == 1 else f"{base}-{occurrence[key]}"
        out.append(
            "    _l("
            f"{line_id!r}, {row['lang']!r}, {row['tier']}, {row['mood']!r}, "
            f"{row['heat']}, {row['text']!r}, {row['meaning']!r}, {row['tone']!r}"
            "),"
        )
    out.append(")")
    out.append(END)
    return "\n".join(out)


def main() -> int:
    rows = load_lines()
    source = TARGET.read_text(encoding="utf-8")
    start = source.index(BEGIN)
    stop = source.index(END) + len(END)
    updated = source[:start] + render(rows) + source[stop:]
    TARGET.write_text(updated, encoding="utf-8")
    print(f"wrote {len(rows)} lines -> {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
