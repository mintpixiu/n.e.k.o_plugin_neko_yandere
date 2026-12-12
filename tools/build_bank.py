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
        assert len(lines) == len(LANGUAGES) * len(MOODS) * len(HEATS), (
            f"{path}: expected 60 lines, got {len(lines)}"
        )
        seen: set[tuple] = set()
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
            assert key not in seen, f"{path}: duplicate combo {key}"
            seen.add(key)
            assert text, f"{path}: empty text {key}"
            if lang != "zh":
                assert meaning, f"{path}: missing meaning {key}"
            for banned in BANNED:
                assert banned not in text, f"{path}: banned word {banned!r} in {key}"
                assert banned not in meaning, f"{path}: banned word {banned!r} in meaning {key}"
            rows.append({
                "lang": lang, "tier": tier, "mood": mood, "heat": heat,
                "text": text, "meaning": meaning, "tone": tone,
            })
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
    for row in rows:
        line_id = f"y{row['lang']}-t{row['tier']}-{row['mood']}-{row['heat']}"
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
