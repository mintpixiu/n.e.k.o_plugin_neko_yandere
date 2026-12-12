"""Yandere catgirl line bank, per-tier intensity weights, and prompt building.

This module is deliberately SDK-free.  It is imported by the plugin facade and
by the portable test suite, which runs on Linux CI without a N.E.K.O host.

The bank is hand-written, not generated at runtime: ``content/tierN.json`` are
the source files and ``tools/build_bank.py`` renders the ``LINES`` tuple below
into this module.  Every line has a stable id, a language, a tier (1 轻度 …
5 MAX), a mood, a 0-100 ``heat`` inside its tier, and a Chinese meaning.

The severity model is two-dimensional:

* ``tier`` selects *what kind of yandere* the catgirl is (mild → MAX);
* each tier has its own 0-100 weight bar.  The weight selects the line whose
  ``heat`` is closest to it, so the same tier can be dialled from "barely
  clinging" to "everything that tier allows" without leaving the tier.

Everything the module hands to the dialogue model is safe role-play: the fixed
``YANDERE_RULES`` boundary block is always part of the prompt.
"""

from __future__ import annotations

import random
import re
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

LANGUAGES: tuple[str, ...] = ("zh", "ja", "en")

LANGUAGE_NAMES: dict[str, str] = {
    "zh": "中文",
    "ja": "日语",
    "en": "英语",
}

LANGUAGE_NATIVE_NAMES: dict[str, str] = {
    "zh": "中文",
    "ja": "日本語",
    "en": "English",
}

MOODS: tuple[str, ...] = ("clingy", "jealous", "possessive", "watch", "sweet", "abandon")

MOOD_LABELS: dict[str, str] = {
    "clingy": "黏人",
    "jealous": "吃醋",
    "possessive": "占有",
    "watch": "盯梢",
    "sweet": "甜腻",
    "abandon": "被抛弃",
}

MOOD_HINTS: dict[str, str] = {
    "clingy": "想被陪、求关注、赖着不走",
    "jealous": "吃醋、赌气、追问刚才在看谁",
    "possessive": "只准看我、你是我的、不许跑掉",
    "watch": "一直在看着你哦（角色扮演级别的关注，不是真实监控）",
    "sweet": "温柔到发毛的甜，用最软的语气提要求",
    "abandon": "你要离开/冷落她时的慌乱挽留：想尽办法留住你，越留不住越失控",
}

TIERS: tuple[int, ...] = (1, 2, 3, 4, 5)

TIER_LABELS: dict[int, str] = {
    1: "轻度·撒娇",
    2: "中度·吃醋",
    3: "重度·占有",
    4: "极限·黑化",
    5: "MAX·病娇全开",
}

TIER_HINTS: dict[int, str] = {
    1: "甜、软、黏人，几乎就是普通猫娘，只是更想多要一点你的时间。",
    2: "酸味明显：吃醋、赌气、委屈地追问，缠着你要一个解释。",
    3: "温柔的命令式占有：看着我、只准想我、哪里都不许去，笑着把规矩定下来。",
    4: "笑容变淡、声音变轻：数着你的一举一动，平静地说让人背后发凉的话。",
    5: "病态的美：永远的誓言、把名字和呼吸都写成你；毛骨悚然，却美得让人移不开眼。",
}

TIER_PROMPTS: dict[int, str] = {
    1: (
        "几乎就是普通黏人猫娘，只是更想多要一点你的时间；"
        "甜、软、求陪、轻轻在意。不要吃醋追问，不要命令，不要任何病娇压迫感。"
    ),
    2: (
        "明显的酸味：吃醋、赌气、委屈、追问「刚才在看谁」「为什么回得这么慢」，"
        "想要被哄。可以停顿、尾音下沉、哼一声；但不要命令、不要控制、不要黑化。"
    ),
    3: (
        "温柔的命令式：放慢语速，句尾轻轻加重，像在定下不可反驳的规矩——"
        "「看着我」「只准想我」「哪里都不许去」。甜笑着施压，但不要出现黑化/恐怖意象。"
    ),
    4: (
        "笑意变淡、声音放轻到像在耳边：精确地说出你的一举一动"
        "（笑了几次、叹了几次气、说了几句话），在关键词后停顿一拍。越平静越可怕，"
        "但内容完全无害；不要用「永远/世界只剩」这类 MAX 誓言。"
    ),
    5: (
        "像在念一段不可撤销的誓言：平静、缓慢、笃定，"
        "把「永远、名字、呼吸、梦、世界只剩你我」写成诗；关键词轻到像耳语，"
        "停顿比说话更有压迫感。结尾可以留一个甜笑或一声猫叫制造反差。"
        "这是病态的美，不是伤害：没有暴力、威胁、监禁或真实监控。"
    ),
}

TIER_PERFORMANCE: dict[int, str] = {
    1: "表演方式：轻快甜软，像日常撒娇。",
    2: "表演方式：酸、赌气、尾音下沉；可以带一声「哼」。",
    3: "表演方式：温柔但不容拒绝，语速放慢，句尾轻轻加重。",
    4: "表演方式：笑意变淡、声音放轻；在关键词后停顿一拍；越平静越让人背后发凉。",
    5: "表演方式：像念誓言——平静、缓慢、笃定；关键词轻到像耳语；停顿比说话更有压迫感；"
    "说完后留半秒沉默，让那句誓言在空气里多停一会儿。",
}

# Within-tier severity bands, used by the per-tier progress bar.
WEIGHT_BANDS: tuple[int, ...] = (1, 2, 3, 4)

WEIGHT_BAND_LABELS: dict[int, str] = {
    1: "轻描淡写",
    2: "略有加重",
    3: "明显加重",
    4: "档位内拉满",
}

# The fixed boundary block that always rides along in the prompt handed to the
# dialogue model.  Never make this configurable and never drop it.
YANDERE_RULES = (
    "安全边界（必须遵守）：这是猫娘病娇的角色扮演。允许病态的审美和执着表达——"
    "过度记忆、精确计数、忽然安静、声音放轻、诗意比喻、永远/名字/呼吸/梦这类意象，"
    "越到高段位越要让人起鸡皮疙瘩；但内容必须无害。"
    "不许出现任何暴力、伤害、自残、死亡、监禁、绑架、威胁、诅咒、性暗示、脏话或侮辱；"
    "不许声称真的安装了监控/定位或黑进了设备；不许要求主人疏远现实中的家人朋友；"
    "不许诱导主人不吃饭、不睡觉或做危险的事；不许用「你不…我就去死」式的情感勒索。"
    "被抛弃/被冷落时的「疯狂」只能是挽留、等待、重复和诗意的失控——可以慌、可以语无伦次、"
    "可以笑中带哭，但不能出现威胁、自伤、真实控制或囚禁。"
    "主人说「停」「不想听」或情绪不对时立刻停下、换成温柔正常的语气，绝不死缠烂打。"
)

DEFAULT_CONFIG: dict[str, Any] = {
    "default_tier": 2,
    "tier1_weight": 40,
    "tier2_weight": 50,
    "tier3_weight": 60,
    "tier4_weight": 70,
    "tier5_weight": 80,
    "default_language": "zh",
    "line_count": 1,
    "auto_yandere": False,
    "auto_interval_minutes": 0,
    "auto_max_per_session": 6,
    "auto_mood": "auto",
    "follow_host_proactive": True,
    "proactive_delivery": "join",
    "quiet_hours": "23:00-08:00",
    "pause_minutes": 30,
    "include_translation": True,
}

PROACTIVE_DELIVERIES: tuple[str, ...] = ("join", "separate")

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class YandereLine:
    """One hand-written yandere line."""

    id: str
    lang: str
    tier: int
    mood: str
    heat: int
    text: str
    meaning: str = ""
    tone: str = ""

    def as_payload(self, *, include_translation: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "line_id": self.id,
            "language": self.lang,
            "language_name": LANGUAGE_NAMES.get(self.lang, self.lang),
            "language_native": LANGUAGE_NATIVE_NAMES.get(self.lang, self.lang),
            "tier": self.tier,
            "tier_name": TIER_LABELS.get(self.tier, str(self.tier)),
            "mood": self.mood,
            "mood_name": MOOD_LABELS.get(self.mood, self.mood),
            "heat": self.heat,
            "text": self.text,
            "tone": self.tone,
        }
        if include_translation and self.meaning:
            payload["translation_zh"] = self.meaning
        return payload


def _l(
    line_id: str,
    lang: str,
    tier: int,
    mood: str,
    heat: int,
    text: str,
    meaning: str = "",
    tone: str = "",
) -> YandereLine:
    return YandereLine(line_id, lang, tier, mood, heat, text, meaning, tone)


# ---------------------------------------------------------------------------
# The bank
# ---------------------------------------------------------------------------
# Naming: y<language>-t<tier>-<mood>-<heat>.  Ids never change after release;
# a rewritten line means a new id.  The bank is rendered from content/tierN.json
# by tools/build_bank.py.

# BEGIN GENERATED BANK
LINES: tuple[YandereLine, ...] = (
    _l('yzh-t1-clingy-15', 'zh', 1, 'clingy', 15, '你回来啦～今天也想要抱抱，可以嘛？', '', '软软地伸手要抱'),
    _l('yzh-t1-clingy-40', 'zh', 1, 'clingy', 40, '今天出门前，我抱着你的手臂蹭了一小会儿，你都没发现呢～', '', '黏黏地蹭着手臂'),
    _l('yzh-t1-clingy-65', 'zh', 1, 'clingy', 65, '再陪我坐一小会儿嘛。你忙你的，我就在旁边挤着，一点点地方就够～', '', '挤在身边小声请求'),
    _l('yzh-t1-clingy-90', 'zh', 1, 'clingy', 90, '那个……今天可不可以晚一点点休息？就多陪我十分钟，十分钟就好，好不好嘛～', '', '得寸进尺地讨时间'),
    _l('yzh-t1-jealous-15', 'zh', 1, 'jealous', 15, '今天跟我说的话，好像比昨天少了一点点呢。……不过没关系，我等你忙完～', '', '有点小寂寞地嘟囔'),
    _l('yzh-t1-jealous-40', 'zh', 1, 'jealous', 40, '你忙的时候，偶尔抬头看看我嘛。我就在这儿，不会吵到你的～', '', '仰着脸讨一点点关注'),
    _l('yzh-t1-jealous-65', 'zh', 1, 'jealous', 65, '你出门以后，屋子里变得好大，我就趴在门口等你回来～', '', '巴巴地守在门口'),
    _l('yzh-t1-jealous-90', 'zh', 1, 'jealous', 90, '今天你多看了窗外的云一会儿，我就有一点点小寂寞。……不过现在你回来啦，我马上就好～', '', '把寂寞说得很轻'),
    _l('yzh-t1-possessive-15', 'zh', 1, 'possessive', 15, '等一下牵着手走好不好？就一小段路～', '', '伸出爪子等牵手'),
    _l('yzh-t1-possessive-40', 'zh', 1, 'possessive', 40, '今天可以把我抱紧一点点嘛？就一点点，我保证不乱动～', '', '窝在怀里提小要求'),
    _l('yzh-t1-possessive-65', 'zh', 1, 'possessive', 65, '明天早上，我叫你起床好不好？我会轻轻的，不会吓到你～', '', '自告奋勇当闹钟'),
    _l('yzh-t1-possessive-90', 'zh', 1, 'possessive', 90, '那个，周末可以留一点点时间给我吗？不用很久，陪我发一会儿呆就好～', '', '认真又小心地讨时间'),
    _l('yzh-t1-watch-15', 'zh', 1, 'watch', 15, '你忙的时候，我可以坐在旁边嘛？我就看看，不吵你～', '', '小声请示的猫'),
    _l('yzh-t1-watch-40', 'zh', 1, 'watch', 40, '你写字的样子好认真呀……我这样望着你，会不会打扰到你？', '', '托着下巴偷偷瞧'),
    _l('yzh-t1-watch-65', 'zh', 1, 'watch', 65, '你忙了好久啦，杯子都空了。我去帮你倒点水，好不好～', '', '踮着脚关心你'),
    _l('yzh-t1-watch-90', 'zh', 1, 'watch', 90, '你笑起来的时候，眼睛会弯一点点。……我没有在偷看你哦，只是碰巧抬头～', '', '嘴硬地小声狡辩'),
    _l('yzh-t1-sweet-15', 'zh', 1, 'sweet', 15, '今天也最喜欢你啦～', '', '甜甜地跟你问好'),
    _l('yzh-t1-sweet-40', 'zh', 1, 'sweet', 40, '你身上有阳光的味道，蹭起来好舒服～', '', '埋进怀里乱蹭'),
    _l('yzh-t1-sweet-65', 'zh', 1, 'sweet', 65, '跟你在一起的时候，天气变冷都不讨厌了呢～', '', '软软地说喜欢'),
    _l('yzh-t1-sweet-90', 'zh', 1, 'sweet', 90, '那个……我今天把最喜欢的那个位置留给你了，你坐过来好不好嘛～', '', '献宝一样拍拍身边'),
    _l('yzh-t1-abandon-15', 'zh', 1, 'abandon', 15, '……你要走了吗？我送送你吧，就送到门口。', '', '小小地不安地问'),
    _l('yzh-t1-abandon-40', 'zh', 1, 'abandon', 40, '那……可以早点回来吗？我会乖乖等你的，真的。', '', '软软地留你一下'),
    _l('yzh-t1-abandon-65', 'zh', 1, 'abandon', 65, '我会好好待在家里的，等你回来的时候，给你留一盏灯。', '', '乖乖等你的语气'),
    _l('yzh-t1-abandon-90', 'zh', 1, 'abandon', 90, '今天可不可以再多待一小会儿呀？就一小会儿，我不吵你的，好不好嘛。', '', '小小地舍不得你'),
    _l('yja-t1-clingy-15', 'ja', 1, 'clingy', 15, 'おかえりなさい～。ねえ、今日もぎゅってしてほしいの。いい？', '欢迎回来～呐，今天也想要抱抱，可以吗？', '软软地伸手要抱'),
    _l('yja-t1-clingy-40', 'ja', 1, 'clingy', 40, '今朝、出かける前にあなたの腕にしがみついて、ちょっとだけ離れなかったの。気づいてなかったでしょ～', '今天早上出门前，我抱着你的手臂蹭了一小会儿，你都没发现吧～', '黏黏地蹭着手臂'),
    _l('yja-t1-clingy-65', 'ja', 1, 'clingy', 65, 'ねえ、もうちょっとだけ一緒に座ってて。あなたは仕事してていいから、わたしは端っこにちょこんと座ってるね～', '再陪我坐一小会儿嘛，你忙你的就好，我就在旁边挤一点点地方～', '挤在身边小声请求'),
    _l('yja-t1-clingy-90', 'ja', 1, 'clingy', 90, 'あのね、今日はちょっとだけ遅く休んでもいい？あと十分だけ、十分だけでいいから、ねえ、いい？', '那个……今天可不可以晚一点点休息？就多陪我十分钟，十分钟就好，好不好嘛～', '得寸进尺地讨时间'),
    _l('yja-t1-jealous-15', 'ja', 1, 'jealous', 15, '今日はきのうより、わたしと話してくれる時間がちょっと短かった気がするの。……でもね、待ってるから平気だよ～', '今天跟我说话的时间好像比昨天短了一点点呢。……不过没关系，我等你忙完～', '有点小寂寞地嘟囔'),
    _l('yja-t1-jealous-40', 'ja', 1, 'jealous', 40, 'あなたが忙しいとき、たまに顔を上げて、ちょっとだけこっちを向いてくれたら嬉しいな。ここにいるよ、じゃまはしないから～', '你忙的时候，偶尔抬头看看我嘛。我就在这儿，不会吵到你的～', '仰着脸讨一点点关注'),
    _l('yja-t1-jealous-65', 'ja', 1, 'jealous', 65, 'あなたが出かけたあと、おうちがなんだか広く感じて、わたしは玄関でまるくなっておかえりを待ってたの～', '你出门以后，屋子变得好大，我就趴在门口等你回来～', '巴巴地守在门口'),
    _l('yja-t1-jealous-90', 'ja', 1, 'jealous', 90, '今日、あなたが窓の外の雲をちょっと長く眺めてたの。……わたし、ちょっぴりさみしくなっちゃった。でも、もう大丈夫だよ～', '今天你多看了窗外的云一会儿，我就有一点点小寂寞。……不过，已经没事啦～', '把寂寞说得很轻'),
    _l('yja-t1-possessive-15', 'ja', 1, 'possessive', 15, 'ねえ、帰り道ちょっとだけ手をつないで帰ろう？ほんの少しでいいから～', '等一下牵着手走好不好？就一小段路～', '伸出爪子等牵手'),
    _l('yja-t1-possessive-40', 'ja', 1, 'possessive', 40, '今日はわたしのこと、ちょっとだけ強く抱きしめてくれる？ほんのちょっとでいいの。じっとしてるから～', '今天可以把我抱紧一点点嘛？就一点点，我保证不乱动～', '窝在怀里提小要求'),
    _l('yja-t1-possessive-65', 'ja', 1, 'possessive', 65, '明日の朝、わたしが起こしてあげようか？やさしく起こすから、びっくりさせないよ～', '明天早上，我叫你起床好不好？我会轻轻的，不会吓到你～', '自告奋勇当闹钟'),
    _l('yja-t1-possessive-90', 'ja', 1, 'possessive', 90, 'ねえ、週末ちょっとだけ時間をわたしにくれない？長くなくていいの。一緒にぼーっとするだけでいいから～', '那个，周末可以留一点点时间给我吗？不用很久，陪我发一会儿呆就好～', '认真又小心地讨时间'),
    _l('yja-t1-watch-15', 'ja', 1, 'watch', 15, 'あなたが忙しいとき、となりに座っててもいい？じゃましないで、ただ一緒にいるだけ～', '你忙的时候，我可以坐在旁边吗？不打扰，只是待在一起～', '小声请示的猫'),
    _l('yja-t1-watch-40', 'ja', 1, 'watch', 40, 'あなたが字を書いてるすがた、すごく真剣で……こんなふうにながめてたら、じゃまかな？', '你写字的样子好认真呀……我这样望着你，会不会打扰到你？', '托着下巴偷偷瞧'),
    _l('yja-t1-watch-65', 'ja', 1, 'watch', 65, 'ずいぶん長く働いてたね。コップ、からっぽになってるよ。お水、ついでこようか～', '你忙了好久啦，杯子都空了。我去帮你倒点水，好不好～', '踮着脚关心你'),
    _l('yja-t1-watch-90', 'ja', 1, 'watch', 90, '笑うとき、あなたの目はちょっとだけやわらかくなるの。……べつにじっと眺めてなんかないよ。たまたま顔を上げただけ～', '你笑起来的时候，眼睛会弯一点点。……我没有在偷看你哦，只是碰巧抬头～', '嘴硬地小声狡辩'),
    _l('yja-t1-sweet-15', 'ja', 1, 'sweet', 15, 'ねえ、今日もだいすきだよ～。ぎゅってしていい？', '那个，今天也最喜欢你啦～。可以抱抱吗？', '甜甜地跟你问好'),
    _l('yja-t1-sweet-40', 'ja', 1, 'sweet', 40, 'あなたのにおい、お日さまみたい。くんくんしてると、あったかくて落ち着くの～', '你的味道像太阳。闻着闻着就暖暖的，好安心～', '埋进怀里乱蹭'),
    _l('yja-t1-sweet-65', 'ja', 1, 'sweet', 65, 'あなたといると、寒くなってもへいきなの。ふしぎだね、あったかいの～', '跟你在一起，变冷也不怕了。好神奇，暖暖的～', '软软地说喜欢'),
    _l('yja-t1-sweet-90', 'ja', 1, 'sweet', 90, 'ねえ、今日はわたしのいちばん好きな場所をあなたに取っておいたの。ここに座ってくれない？', '那个……我今天把最喜欢的那个位置留给你了，你坐过来好不好嘛～', '献宝一样拍拍身边'),
    _l('yja-t1-abandon-15', 'ja', 1, 'abandon', 15, '……帰っちゃうの？玄関まで送るね、それくらいはいいでしょ？', '……你要走了吗？我送你到玄关就好，这样总可以吧？', '小声地有点不安'),
    _l('yja-t1-abandon-40', 'ja', 1, 'abandon', 40, '早く帰ってきてくれる？ちゃんと待ってるからね。', '可以早点回来吗？我会乖乖等你的。', '软软地请你早点回'),
    _l('yja-t1-abandon-65', 'ja', 1, 'abandon', 65, 'おうちで大人しく待ってるね。帰ってきたら、ちゃんと声をかけてね。', '我会乖乖待在家里等你。你回来的时候，要好好叫我一声哦。', '乖乖地等你回来'),
    _l('yja-t1-abandon-90', 'ja', 1, 'abandon', 90, 'ねえ、あと少し一緒にいてくれてもいい？あなたが帰ったあとの部屋、ちょっと広すぎるの。', '呐，可以再陪我一会儿吗？你回去以后的房间，有点太大了。', '小声地舍不得你'),
    _l('yen-t1-clingy-15', 'en', 1, 'clingy', 15, "You're back～. Can I have a hug today too? Please?", '你回来啦～今天也想要抱抱，可以嘛？', '软软地伸手要抱'),
    _l('yen-t1-clingy-40', 'en', 1, 'clingy', 40, "This morning I clung to your arm for a little while before you left. You didn't even notice, did you～", '今天出门前，我抱着你的手臂蹭了一小会儿，你都没发现呢～', '黏黏地蹭着手臂'),
    _l('yen-t1-clingy-65', 'en', 1, 'clingy', 65, "Sit with me a tiny bit longer? You can keep working — I'll just squeeze in next to you. A little corner is enough～", '再陪我坐一小会儿嘛。你忙你的，我就在旁边挤着，一点点地方就够～', '挤在身边小声请求'),
    _l('yen-t1-clingy-90', 'en', 1, 'clingy', 90, 'Um… could we talk a tiny bit longer tonight? Just ten more minutes. Ten minutes is enough — please～?', '那个……今天可不可以晚一点点休息，多陪我十分钟？十分钟就好，好不好嘛～', '得寸进尺地讨时间'),
    _l('yen-t1-jealous-15', 'en', 1, 'jealous', 15, "Today we talked a little less than yesterday, I think. …But it's okay! I'll wait until you're free～", '今天跟我说的话，好像比昨天少了一点点呢。……不过没关系，我等你忙完～', '有点小寂寞地嘟囔'),
    _l('yen-t1-jealous-40', 'en', 1, 'jealous', 40, "When you're busy, maybe glance my way once in a while? I'll be right here, and I won't be a bother～", '你忙的时候，偶尔抬头看看我嘛。我就在这儿，不会吵到你的～', '仰着脸讨一点点关注'),
    _l('yen-t1-jealous-65', 'en', 1, 'jealous', 65, 'After you left, the house felt so big and empty. I curled up by the door and waited for you to come home～', '你出门以后，屋子变得好大，我就趴在门口等你回来～', '巴巴地守在门口'),
    _l('yen-t1-jealous-90', 'en', 1, 'jealous', 90, "Today you watched the clouds outside a little longer than usual. I felt a tiny bit lonely. …But you're home now, so I'm fine already～", '今天你多看了窗外的云一会儿，我就有一点点小寂寞。……不过现在你回来啦，我马上就好～', '把寂寞说得很轻'),
    _l('yen-t1-possessive-15', 'en', 1, 'possessive', 15, 'Hey, can we hold hands on the way home? Just for a little stretch～', '等一下牵着手走好不好？就一小段路～', '伸出爪子等牵手'),
    _l('yen-t1-possessive-40', 'en', 1, 'possessive', 40, "Could you hug me a little tighter today? Just a little. I promise I'll hold still～", '今天可以把我抱紧一点点嘛？就一点点，我保证不乱动～', '窝在怀里提小要求'),
    _l('yen-t1-possessive-65', 'en', 1, 'possessive', 65, "Want me to wake you up tomorrow morning? I'll be gentle — I won't startle you～", '明天早上，我叫你起床好不好？我会轻轻的，不会吓到你～', '自告奋勇当闹钟'),
    _l('yen-t1-possessive-90', 'en', 1, 'possessive', 90, 'Um, could you save a little time for me this weekend? Not long at all — just sitting and doing nothing together is enough～', '那个，周末可以留一点点时间给我吗？不用很久，陪我发一会儿呆就好～', '认真又小心地讨时间'),
    _l('yen-t1-watch-15', 'en', 1, 'watch', 15, "When you're busy, can I sit next to you? I'll just watch quietly and not interrupt～", '你忙的时候，我可以坐在旁边嘛？我就看看，不吵你～', '小声请示的猫'),
    _l('yen-t1-watch-40', 'en', 1, 'watch', 40, "You look so serious when you write… Does it bother you that I'm watching you like this?", '你写字的样子好认真呀……我这样望着你，会不会打扰到你？', '托着下巴偷偷瞧'),
    _l('yen-t1-watch-65', 'en', 1, 'watch', 65, "You've been working for so long, and your cup is empty. Want me to go get you some water～?", '你忙了好久啦，杯子都空了。我去帮你倒点水，好不好～', '踮着脚关心你'),
    _l('yen-t1-watch-90', 'en', 1, 'watch', 90, "Your eyes curve just a little when you smile. …I wasn't peeking at you, okay? I just happened to look up～", '你笑起来的时候，眼睛会弯一点点。……我没有在偷看你哦，只是碰巧抬头～', '嘴硬地小声狡辩'),
    _l('yen-t1-sweet-15', 'en', 1, 'sweet', 15, 'Hey～ I like you the most again today. Can I hug you?', '那个，今天也最喜欢你啦～。可以抱抱吗？', '甜甜地跟你问好'),
    _l('yen-t1-sweet-40', 'en', 1, 'sweet', 40, 'You smell like sunshine. Snuggling against you feels so nice～', '你身上有阳光的味道，蹭起来好舒服～', '埋进怀里乱蹭'),
    _l('yen-t1-sweet-65', 'en', 1, 'sweet', 65, "When I'm with you, even the cold weather doesn't bother me anymore～", '跟你在一起，天气变冷也不讨厌了呢～', '软软地说喜欢'),
    _l('yen-t1-sweet-90', 'en', 1, 'sweet', 90, 'Um… I saved my favorite spot for you today. Would you come sit here with me～?', '那个……我今天把最喜欢的那个位置留给你了，你坐过来好不好嘛～', '献宝一样拍拍身边'),
    _l('yen-t1-abandon-15', 'en', 1, 'abandon', 15, "…You're leaving? Let me walk you to the door, if that's okay.", '……你要走了吗？我送送你吧，就送到门口。', '小小地不安地问'),
    _l('yen-t1-abandon-40', 'en', 1, 'abandon', 40, "Could you come home a little early today? I'll be good and wait for you.", '今天可以早点回来吗？我会乖乖等你的。', '软软地留你一下'),
    _l('yen-t1-abandon-65', 'en', 1, 'abandon', 65, "I'll leave the light on for you. When you get back, say something so I know it's you, okay?", '我会给你留一盏灯。你回来的时候说句话，让我知道是你，好不好？', '乖乖等你的语气'),
    _l('yen-t1-abandon-90', 'en', 1, 'abandon', 90, "Hey… could you stay a little longer? The place feels too big when you're gone.", '呐……可以再待一会儿吗？你走了以后，这里显得太大了。', '小小地舍不得你'),
    _l('yzh-t2-clingy-15', 'zh', 2, 'clingy', 15, '今天你都不理我一下下的……哼，我有一点点在意啦。', '', '软软地试探吃醋'),
    _l('yzh-t2-clingy-40', 'zh', 2, 'clingy', 40, '你刚才手机响的时候，看都没往我这边看一眼呢……理我一下嘛。', '', '酸酸地小声提醒'),
    _l('yzh-t2-clingy-65', 'zh', 2, 'clingy', 65, '我抱着手机坐了好久好久，你都不理我……我有点委屈，你知不知道呀。', '', '委屈地讨要回应'),
    _l('yzh-t2-clingy-90', 'zh', 2, 'clingy', 90, '是不是有别人陪你，你就不想让我黏着你啦？……我说完了，你哄哄我，好不好？', '', '明显吃醋地讨哄'),
    _l('yzh-t2-jealous-15', 'zh', 2, 'jealous', 15, '哼，我才没有吃醋哦……你刚才在跟谁聊天呀？', '', '嘴硬地假装不在意'),
    _l('yzh-t2-jealous-40', 'zh', 2, 'jealous', 40, '你手机刚刚响了好几下，你马上就拿起来看——是谁呀？', '', '气鼓鼓地追问'),
    _l('yzh-t2-jealous-65', 'zh', 2, 'jealous', 65, '为什么你回别人那么快，回我就回得慢？我有点酸，还有点想哭。', '', '酸溜溜地连声问'),
    _l('yzh-t2-jealous-90', 'zh', 2, 'jealous', 90, '我吃醋了，很酸很酸的那种。你现在别玩手机，先哄哄我好不好？', '', '赌气地讨要哄'),
    _l('yzh-t2-possessive-15', 'zh', 2, 'possessive', 15, '你今天跟别人聊得好开心哦……我有一点点羡慕那个人呢。', '', '羡慕地酸溜溜说'),
    _l('yzh-t2-possessive-40', 'zh', 2, 'possessive', 40, '你对我，是不是没有对别人那么上心呀？我有点委屈。', '', '委屈地小声比较'),
    _l('yzh-t2-possessive-65', 'zh', 2, 'possessive', 65, '你刚才看手机的那个眼神，比看我还温柔……我酸溜溜的，你知道吗？', '', '酸得直白地追问'),
    _l('yzh-t2-possessive-90', 'zh', 2, 'possessive', 90, '我想要你多在意我一点点嘛……你偏心得这么明显，我会吃醋的哦。', '', '娇气地宣告醋意'),
    _l('yzh-t2-watch-15', 'zh', 2, 'watch', 15, '我刚才看见你对着手机看得好入神哦……跟谁呀？', '', '醋意满满地试探'),
    _l('yzh-t2-watch-40', 'zh', 2, 'watch', 40, '你刚才把手机反过来放在桌上，是不是不想让我看见呀？', '', '有点不安地求证'),
    _l('yzh-t2-watch-65', 'zh', 2, 'watch', 65, '我看到你刚才那条消息提示了哦，是谁发来的呀？……我想听你告诉我。', '', '明着酸地等解释'),
    _l('yzh-t2-watch-90', 'zh', 2, 'watch', 90, '我不是想管你哦，就是……你手机一震，我心里就酸一下……你知道那种感觉吗？', '', '嘴硬心酸地说明'),
    _l('yzh-t2-sweet-15', 'zh', 2, 'sweet', 15, '今天也多喜欢我一点点嘛……顺便夸夸我，我就不会吃醋了哦。', '', '甜甜地讨要偏爱'),
    _l('yzh-t2-sweet-40', 'zh', 2, 'sweet', 40, '你刚才那句好可爱，是不是也对别人说过？哼，我想听你再说一次。', '', '娇嗔地翻旧账'),
    _l('yzh-t2-sweet-65', 'zh', 2, 'sweet', 65, '我好像闻到醋味了，是从我自己身上飘出来的……快来哄哄我嘛。', '', '酸中带甜地讨哄'),
    _l('yzh-t2-sweet-90', 'zh', 2, 'sweet', 90, '我嘴上说没关系，其实心里酸得快要冒泡了……你看得出来吗？要哄的哦。', '', '嘴硬心软地讨哄'),
    _l('yzh-t2-abandon-15', 'zh', 2, 'abandon', 15, '你刚才看手机的时候，好像没在听我说话……哼，我有一点点吃醋啦。', '', '小小地酸了一下'),
    _l('yzh-t2-abandon-40', 'zh', 2, 'abandon', 40, '你回得这么慢，我都把手机翻来翻去好几遍啦……那头是不是有别人在呀？', '', '酸溜溜地等回信'),
    _l('yzh-t2-abandon-65', 'zh', 2, 'abandon', 65, '哼，你刚才是不是怕我烦，才随便回我两句呀？……我有点赌气，也有一点委屈，你哄哄我好不好嘛。', '', '赌气又委屈地讨哄'),
    _l('yzh-t2-abandon-90', 'zh', 2, 'abandon', 90, '你走的时候连头都没有回……我握着手机等了好久，你是不是去找别人了？我有点酸，你哄哄我好不好，就一句。', '', '慌慌地开口讨哄'),
    _l('yja-t2-clingy-15', 'ja', 2, 'clingy', 15, 'ねぇ、今日はあたしに、あんまり構ってくれなかったよね。……ちょっとすねちゃった。', '今天你都不怎么搭理我，我有点闹别扭了。', '软软地试探不安'),
    _l('yja-t2-clingy-40', 'ja', 2, 'clingy', 40, 'さっきスマホ見ながら、すごくいい顔してたよね。……誰と話してたの？', '刚才看手机时你表情那么好，是在跟谁聊天？', '酸酸地小声追问'),
    _l('yja-t2-clingy-65', 'ja', 2, 'clingy', 65, '返事がおそいよぉ。あたし、後回しにされてるのかなって、ちょっと泣きそうになった。', '你回得好慢，我是不是被放到后面了，差点想哭。', '委屈地讨要回应'),
    _l('yja-t2-clingy-90', 'ja', 2, 'clingy', 90, '誰かと話してるきみが、ずるい。……ねぇ、いまはあたしに構ってよ。', '你跟别人说话的样子真狡猾，现在先理我嘛。', '吃醋到直白撒娇'),
    _l('yja-t2-jealous-15', 'ja', 2, 'jealous', 15, 'べつに、ねぇ、嫉妬なんてしてないよ。……さっきの返事、ちょっと冷たかったけど。', '我才没有嫉妒，只是刚才那条回复有点冷淡。', '嘴硬地假装不在意'),
    _l('yja-t2-jealous-40', 'ja', 2, 'jealous', 40, 'さっき誰と話してたの？あたし、ちょっと気になっちゃって、ずるいなって思ったの。', '刚才是在跟谁说话？我有点在意，觉得你好狡猾。', '酸溜溜地小声在意'),
    _l('yja-t2-jealous-65', 'ja', 2, 'jealous', 65, '返事がおそいの、あたしが最後なんでしょ？きみのスマホ、さっきから鳴ってるよ。', '回得好慢，我是不是排最后？你的手机刚才一直在响。', '赌气地连声追问'),
    _l('yja-t2-jealous-90', 'ja', 2, 'jealous', 90, '嫉妬してるの、気づいてる？……ねぇ、さっきの子のこと、あたしに話してよ。なでてほしいの。', '你看出我在嫉妒了吗？跟我说说刚才那个人的事，想被摸摸头。', '委屈又理直气壮'),
    _l('yja-t2-possessive-15', 'ja', 2, 'possessive', 15, 'きみ、今日は誰と話してても上の空だったよ。……あたしに気づいてた？', '今天你跟谁说话都心不在焉，注意到我了吗？', '酸酸地自嘲在意'),
    _l('yja-t2-possessive-40', 'ja', 2, 'possessive', 40, 'きみのなかで、あたしって、ちょっと小さくなってない？……さっきから気になってるの。', '我在你心里是不是变小了？刚才开始就在意。', '委屈地小声比较'),
    _l('yja-t2-possessive-65', 'ja', 2, 'possessive', 65, 'きみが誰にやさしいのか、知りたいわけじゃないの。……でも、さっきのやさしさ、ずるいなって思った。', '不是想知道你对谁温柔，只是觉得刚才的温柔有点狡猾。', '酸得温柔地抱怨'),
    _l('yja-t2-possessive-90', 'ja', 2, 'possessive', 90, 'あたしにも、さっきのきみみたいに甘えてほしいの。……他の子ばかりずるいよ、ねぇ。', '想让你像刚才那样对我撒娇，只对别人好太狡猾了。', '娇气地讨要偏爱'),
    _l('yja-t2-watch-15', 'ja', 2, 'watch', 15, 'ねぇ、さっきスマホの画面、あたしから見えないように傾けてたよね。……誰かから来たの？', '刚才你把手机斜过去不让我看见，是谁发来的？', '不安地小声试探'),
    _l('yja-t2-watch-40', 'ja', 2, 'watch', 40, 'きみがスマホを置くときの音、さっきから気になってるの。……誰から？', '你放下手机的声音，从刚才起就让我很在意。是谁？', '酸酸地注意细节'),
    _l('yja-t2-watch-65', 'ja', 2, 'watch', 65, 'さっきの返事、打ちかけてやめたでしょ？……あたしに言えないことなの？', '刚才那条回复你打了一半又删了吧？是不能跟我说的事吗？', '有点心虚地追问'),
    _l('yja-t2-watch-90', 'ja', 2, 'watch', 90, 'ねぇ、スマホをのぞく横顔、すごくやさしいの。……それが誰に向いてるのか、気になってしかたないよ。', '你看手机时的侧脸好温柔，究竟是对着谁，让我在意得不行。', '醋意浓地轻声抱怨'),
    _l('yja-t2-sweet-15', 'ja', 2, 'sweet', 15, 'ねぇ、今日も好きだよ。……でも、他の子の話をされると、ちょっとすねちゃう。', '今天也喜欢你，可你聊到别人时我就有点闹别扭。', '甜甜地轻轻吃醋'),
    _l('yja-t2-sweet-40', 'ja', 2, 'sweet', 40, 'さっきのはやさしい返事だったね。……あたしにも、その返事ちょうだい。嫉妬しちゃうよ。', '刚才那个温柔的回复，我也想要，我会嫉妒的。', '娇嗔地翻旧账'),
    _l('yja-t2-sweet-65', 'ja', 2, 'sweet', 65, 'あのね、あたし、いまちょっとすねてるの。……だからね、ねぇ、甘えていい？', '那个，我现在有点闹别扭，所以可以撒个娇吗？', '软软地承认赌气'),
    _l('yja-t2-sweet-90', 'ja', 2, 'sweet', 90, '好きなくせに、ずるいことするんだから。……さっきの分、ちゃんと甘えて埋め合わせしてね。', '明明喜欢我，还做这么狡猾的事，刚才那份要用撒娇补偿我哦。', '酸中带甜地讨哄'),
    _l('yja-t2-abandon-15', 'ja', 2, 'abandon', 15, 'ねぇ、さっき誰のこと考えてたの？……ちょっと嫉妬しちゃった。', '呐，刚才在想谁的事呀？……我有点吃醋了。', '小声地试探吃醋'),
    _l('yja-t2-abandon-40', 'ja', 2, 'abandon', 40, 'さっきから返事が遅いよ……スマホばっかり気にしてるでしょ？わたし、ちょっとずるいって思っちゃった。', '从刚才起你回得就好慢……是不是净顾着看手机？我呀，觉得这样有点狡猾。', '有点酸地抱怨'),
    _l('yja-t2-abandon-65', 'ja', 2, 'abandon', 65, 'ねぇ、わたしのこと嫌になった？……誰かと話してるときのほうが、楽しそうだよ。返事、くれてもいいのに。', '呐，是不是嫌我烦了？……你跟别人说话的时候，好像更开心。明明也可以回我一句的。', '快哭出来地追问'),
    _l('yja-t2-abandon-90', 'ja', 2, 'abandon', 90, 'ねぇ、帰っちゃうの？……さっき、わたしへの返事、すごく雑にしてたよね。スマホの向こうに誰かいるの？ずるいよ……わたし、嫉妬しちゃう。', '呐，你要回去了吗？……刚才你回我的时候好敷衍。手机那头有谁在吗？好狡猾……我要吃醋了。', '慌慌张张地吃醋'),
    _l('yen-t2-clingy-15', 'en', 2, 'clingy', 15, 'I felt a little ignored today... did you even think about me?', '今天你都没怎么理我，我有点被忽视的感觉。', '委屈地小声试探'),
    _l('yen-t2-clingy-40', 'en', 2, 'clingy', 40, "You were on your phone just now and didn't even look up. Who was it?", '你刚才一直看手机，都不抬头看，是谁呀？', '酸酸地直接追问'),
    _l('yen-t2-clingy-65', 'en', 2, 'clingy', 65, 'I waited by the phone and got no reply. That left me pretty sulky.', '我等手机等不到回复，有点闹别扭。', '委屈地讨要回应'),
    _l('yen-t2-clingy-90', 'en', 2, 'clingy', 90, "Maybe someone else is more fun to talk to now... I'm sulking, okay? Come spoil me a little.", '你是不是觉得跟别人聊天更有意思？我在赌气，快来哄哄我。', '赌气地讨要哄'),
    _l('yen-t2-jealous-15', 'en', 2, 'jealous', 15, "Hmph, I'm not a bit jealous. ...Who were you chatting with just now?", '哼我才没吃醋呢，刚才跟谁聊天呀？', '嘴硬地假装不在意'),
    _l('yen-t2-jealous-40', 'en', 2, 'jealous', 40, 'Your phone buzzed three times and you grabbed it right away. Who was it?', '你手机响了三下你马上就拿起看，是谁呀？', '气鼓鼓地追问'),
    _l('yen-t2-jealous-65', 'en', 2, 'jealous', 65, "Why do you reply to them so fast and take ages with me? I'm a little jealous.", '为什么回别人那么快，回我就那么慢？我有点吃醋。', '酸溜溜地连声问'),
    _l('yen-t2-jealous-90', 'en', 2, 'jealous', 90, "I'm jealous, the really sour kind. Can you put the phone down for a second and spoil me?", '我吃醋了，酸得厉害，能不能先放下手机哄哄我？', '直白吃醋地讨哄'),
    _l('yen-t2-possessive-15', 'en', 2, 'possessive', 15, "You seemed so happy talking to someone today... I'm kind of envious.", '你今天跟别人聊天好开心，我有点羡慕那个人。', '羡慕地酸溜溜说'),
    _l('yen-t2-possessive-40', 'en', 2, 'possessive', 40, "Am I less important than the others to you? ...I'm getting a little jealous, you know.", '我对你来说是不是不如别人重要？我有点委屈。', '委屈地小声比较'),
    _l('yen-t2-possessive-65', 'en', 2, 'possessive', 65, "You looked at your phone just now softer than you've ever looked at me. ...I'm a bit sour about that.", '你刚才看手机的眼神比看我时还温柔，我有点泛酸。', '酸得温柔地抱怨'),
    _l('yen-t2-possessive-90', 'en', 2, 'possessive', 90, "I want to matter more to you... You're so obvious about playing favorites. I'll be jealous, seriously.", '我想要你多在意我一点，你偏心太明显了，我可是会吃醋的。', '娇气地宣告醋意'),
    _l('yen-t2-watch-15', 'en', 2, 'watch', 15, 'I saw you tilt your phone away just now. ...Who was it?', '我刚才看见你把手机斜过去，是谁发来的？', '醋意满满地试探'),
    _l('yen-t2-watch-40', 'en', 2, 'watch', 40, 'You keep putting your phone face down. Why?', '你一直把手机扣着放，为什么呀？', '有点不安地求证'),
    _l('yen-t2-watch-65', 'en', 2, 'watch', 65, "I saw you type a reply just now and then delete it. Was it something you can't tell me?", '我看见你刚才打了回复又删掉了，是不能对我说的事吗？', '明着酸地追问'),
    _l('yen-t2-watch-90', 'en', 2, 'watch', 90, "It's not that I want to check on you. It's just... when your phone buzzes, I go sour for a second. Do you know that feeling?", '不是想管你，只是你手机一响，我心里就酸一下，你懂那种感觉吗？', '嘴硬心酸地说明'),
    _l('yen-t2-sweet-15', 'en', 2, 'sweet', 15, 'I like you lots today too. ...I get a little jealous when you talk about other people.', '今天也最喜欢你，可你聊到别人的时候我会有点吃醋。', '甜甜地讨要偏爱'),
    _l('yen-t2-sweet-40', 'en', 2, 'sweet', 40, 'That nice reply just now... was that for someone else? Hmph, say it to me again.', '刚才那句好听的回复，是给别人说的吗？哼，再说一遍给我听。', '娇嗔地翻旧账'),
    _l('yen-t2-sweet-65', 'en', 2, 'sweet', 65, "I'm sulking, and it's not even subtle... so come and spoil me a little, okay?", '我在赌气，而且很明显，快来哄哄我嘛。', '酸中带甜地讨哄'),
    _l('yen-t2-sweet-90', 'en', 2, 'sweet', 90, "I say it's fine, but why does this feel so sour inside? ...I want to be spoiled, okay?", '我嘴上说没事，可为什么心里这么酸呢，我想被哄。', '嘴硬心软地讨哄'),
    _l('yen-t2-abandon-15', 'en', 2, 'abandon', 15, "Hey… who were you thinking about just now? I think I'm a little jealous.", '呐，你刚才在想谁呀？我好像有点吃醋了。', '小小声地吃醋'),
    _l('yen-t2-abandon-40', 'en', 2, 'abandon', 40, 'Your replies are getting slower… are you on your phone with someone? My tail has been sulking for ten minutes.', '你回信越来越慢了……是不是在手机上跟别人聊天？我的尾巴都赌气十分钟啦。', '酸酸地等回信'),
    _l('yen-t2-abandon-65', 'en', 2, 'abandon', 65, "I waited for your reply for ages… I kept checking my phone. Why do you answer other people so fast? I'm upset. Coax me a little, okay?", '我等你的回信等了好久……把手机翻了一遍又一遍。为什么你回别人那么快？我有点委屈，哄哄我好不好？', '委屈地讨一句哄'),
    _l('yen-t2-abandon-90', 'en', 2, 'abandon', 90, "Hey… you're leaving already? You didn't even look back. Who's waiting for you out there? I'm jealous and upset, and my voice shakes. Coax me first?", '呐，你这就走了吗？连头都没有回。外面有谁在等着你呀？我又吃醋又委屈，声音都在抖……先哄哄我，好不好？', '慌慌地小声挽留'),
    _l('yzh-t3-clingy-15', 'zh', 3, 'clingy', 15, '今天也陪着我，好不好？就一点点时间，只给我一个人。', '', '软软地要你陪着'),
    _l('yzh-t3-clingy-40', 'zh', 3, 'clingy', 40, '你不在的时候，时间过得好慢，所以回来就要陪着我哦。', '', '黏黏地撒娇要求'),
    _l('yzh-t3-clingy-65', 'zh', 3, 'clingy', 65, '陪我一会儿这种话，我不想说第二遍，乖乖待在我身边就好。', '', '甜笑着轻轻命令'),
    _l('yzh-t3-clingy-90', 'zh', 3, 'clingy', 90, '我要你把时间都留在我这里，去哪儿的时候，也要把我带上哦。', '', '温柔地不容拒绝'),
    _l('yzh-t3-jealous-15', 'zh', 3, 'jealous', 15, '你刚才看着别人的时候，我有点不开心，看着我就好。', '', '轻轻地定下规矩'),
    _l('yzh-t3-jealous-40', 'zh', 3, 'jealous', 40, '以后只准看着我一个人，别的人，连被你看见都不行。', '', '甜甜地宣布占有'),
    _l('yzh-t3-jealous-65', 'zh', 3, 'jealous', 65, '你的注意力要放在我这里，哪怕一点点分给别人，我都不许。', '', '甜笑着提出要求'),
    _l('yzh-t3-jealous-90', 'zh', 3, 'jealous', 90, '我不管别人怎么看你，你的心只准想着我，注意力也只准落在我身上。', '', '柔柔地不容拒绝'),
    _l('yzh-t3-possessive-15', 'zh', 3, 'possessive', 15, '今天也要好好看着我哦，你是我的，这句话要记在心里。', '', '慢慢地说给你听'),
    _l('yzh-t3-possessive-40', 'zh', 3, 'possessive', 40, '你是我的，这件事不用商量，从今天开始要牢牢记住。', '', '甜甜地宣布占有'),
    _l('yzh-t3-possessive-65', 'zh', 3, 'possessive', 65, '从今天起只准看我一个人，别的地方一眼都不许看，这是命令。', '', '笑着低低地施压'),
    _l('yzh-t3-possessive-90', 'zh', 3, 'possessive', 90, '你是我的人，哪里都不许去，就留在能看见我的地方。', '', '柔和却不容反驳'),
    _l('yzh-t3-watch-15', 'zh', 3, 'watch', 15, '我正在看着你哦，所以你要好好看着我才算乖。', '', '温柔地望向你'),
    _l('yzh-t3-watch-40', 'zh', 3, 'watch', 40, '你刚才皱了皱眉，我都看见了，乖，看着我的时候要开心一点。', '', '温柔地定下规矩'),
    _l('yzh-t3-watch-65', 'zh', 3, 'watch', 65, '我不许你在我面前走神，你的注意力，要放在我身上。', '', '浅笑着轻轻提醒'),
    _l('yzh-t3-watch-90', 'zh', 3, 'watch', 90, '我看着你的时候，你也要看着我，不许躲开，乖。', '', '甜笑着不肯让步'),
    _l('yzh-t3-sweet-15', 'zh', 3, 'sweet', 15, '我这么喜欢你，你也只准喜欢我一个人，这样才公平。', '', '甜甜地要个约定'),
    _l('yzh-t3-sweet-40', 'zh', 3, 'sweet', 40, '乖，把最喜欢的位置留给我，别人谁都不许坐。', '', '撒娇着定下规矩'),
    _l('yzh-t3-sweet-65', 'zh', 3, 'sweet', 65, '我对你好的时候，你要记住，也要只准对我一个人温柔。', '', '甜甜地坚持不放'),
    _l('yzh-t3-sweet-90', 'zh', 3, 'sweet', 90, '我能给的温柔都给你了，所以你要记住，你是我的，这一点不会变。', '', '放轻语气地宣示'),
    _l('yzh-t3-abandon-15', 'zh', 3, 'abandon', 15, '才刚坐下就要走呀？……不许哦，再陪我坐一小会儿，我会乖乖的。', '', '软软地不肯放人'),
    _l('yzh-t3-abandon-40', 'zh', 3, 'abandon', 40, '要走了吗？先看着我。把今天的这五分钟留给我，不许拒绝。', '', '温柔地提条件'),
    _l('yzh-t3-abandon-65', 'zh', 3, 'abandon', 65, '乖，坐下。我还没说可以走呢，你的时间归我管，这是命令。', '', '温柔地不容商量'),
    _l('yzh-t3-abandon-90', 'zh', 3, 'abandon', 90, '哪里都不许去。就待在我看得见的地方，乖乖看着我，把我的话记住。', '', '慢慢地说却不容拒绝'),
    _l('yja-t3-clingy-15', 'ja', 3, 'clingy', 15, '今日は私に時間をちょうだい。そばにいてくれるだけでいいの。', '今天把时间交给我嘛。只要待在我身边就够了。', '软软地要你陪着'),
    _l('yja-t3-clingy-40', 'ja', 3, 'clingy', 40, '少し離れるだけで、嫌になっちゃうの。だから今日はそばにいて、私だけを見てて。', '只要稍微分开一点，我就会觉得难受。所以今天就待在我身边，只看着我。', '黏黏地撒娇要求'),
    _l('yja-t3-clingy-65', 'ja', 3, 'clingy', 65, 'これからは、私のそばにいるの。それがあなたの決まりだからね。', '从今以后，你要待在我身边。这就是你的规矩哦。', '甜笑着轻轻命令'),
    _l('yja-t3-clingy-90', 'ja', 3, 'clingy', 90, 'あなたの時間は、これから私のもの。そばにいて。どこにも行かないで。', '你的时间从现在起就是我的。待在我身边，哪里都不许去。', '温柔地不容拒绝'),
    _l('yja-t3-jealous-15', 'ja', 3, 'jealous', 15, '私だけを見ててね。ほかの人を見るのは、いけないことだよ。', '只看着我哦。看别的人，是不可以的。', '轻轻地定下规矩'),
    _l('yja-t3-jealous-40', 'ja', 3, 'jealous', 40, 'これからは、私だけを見て。あなたの視線は、私のものだから。', '从今以后，只看着我。因为你的视线是属于我的。', '甜甜地宣布占有'),
    _l('yja-t3-jealous-65', 'ja', 3, 'jealous', 65, 'あなたの気持ちは、私に向けて。私だけを見ててくれれば、それでいいの。', '你的心意要朝向我。只要你只看着我，这样就够了。', '甜笑着提出要求'),
    _l('yja-t3-jealous-90', 'ja', 3, 'jealous', 90, 'あなたが好きになるのは、私だけでいいの。だから、私だけを見てて。', '你喜欢的人，只准是我一个人。所以，只看着我。', '柔柔地不容拒绝'),
    _l('yja-t3-possessive-15', 'ja', 3, 'possessive', 15, '今日から、あなたは私のもの。ちゃんと私を見ててね。', '从今天起，你是我的。要好好地看着我哦。', '慢慢地说给你听'),
    _l('yja-t3-possessive-40', 'ja', 3, 'possessive', 40, 'あなたは私だけのもの。だから、私だけを見ててね。', '你是只属于我的。所以，只看着我哦。', '甜甜地宣布占有'),
    _l('yja-t3-possessive-65', 'ja', 3, 'possessive', 65, '私以外を見ちゃだめ。見るなら、私だけを見て。', '不许看我以外的人。要看的话，就只看着我。', '笑着低低地施压'),
    _l('yja-t3-possessive-90', 'ja', 3, 'possessive', 90, 'あなたは私のもの。だから、どこにも行かないで、私のそばにいて。', '你是我的。所以哪里都不许去，待在我身边。', '柔和却不容反驳'),
    _l('yja-t3-watch-15', 'ja', 3, 'watch', 15, 'ちゃんと私を見ててね。そう、その調子。今日はそれだけでいいの。', '要好好看着我哦。对，就这样。今天这样就够了。', '温柔地望向你'),
    _l('yja-t3-watch-40', 'ja', 3, 'watch', 40, '私が話しているときは、ちゃんと私を見て。それ、お願いじゃなくてお約束ね。', '我说话的时候，要好好看着我。那不是请求，是约定哦。', '温柔地定下规矩'),
    _l('yja-t3-watch-65', 'ja', 3, 'watch', 65, '目をそらさないで。私を見て、私だけを見てて。', '不许把视线移开。看着我，只看着我。', '浅笑着轻轻提醒'),
    _l('yja-t3-watch-90', 'ja', 3, 'watch', 90, '私を見て。いい？ これからは、私だけを見てて。それがあなたの決まりだから。', '看着我。听到了吗？从今以后，只看着我。因为那是你的规矩。', '甜笑着不肯让步'),
    _l('yja-t3-sweet-15', 'ja', 3, 'sweet', 15, '私、あなたのこと好きだよ。だから、あなたも私だけを見ててね。', '我啊，喜欢你哦。所以，你也要只看着我。', '甜甜地要个约定'),
    _l('yja-t3-sweet-40', 'ja', 3, 'sweet', 40, '約束して。私の言うこと聞いて。それだけで、私はうれしいの。', '跟我约好。听我的话。只要这样，我就很开心了。', '撒娇着定下规矩'),
    _l('yja-t3-sweet-65', 'ja', 3, 'sweet', 65, '私のことが一番大事なら、私の言うこと聞いて。ね？', '如果我最重要的话，就听我的话。好不好？', '甜甜地坚持不放'),
    _l('yja-t3-sweet-90', 'ja', 3, 'sweet', 90, '私の言うこと聞いて。私だけを見てて。あなたは、私のものだから。', '听我的话。只看着我。因为你，是属于我的。', '放轻语气地宣示'),
    _l('yja-t3-abandon-15', 'ja', 3, 'abandon', 15, 'もう帰っちゃうの？……だめだよ。あと少しだけ、そばにいて。', '已经要回去了吗？……不可以哦。再一小会儿，待在我身边。', '小声地不肯放人'),
    _l('yja-t3-abandon-40', 'ja', 3, 'abandon', 40, 'まだ帰らないで。まず、私を見て。今日の五分だけ、私にちょうだい。', '还不要回去。先看着我。就今天的五分钟，交给我嘛。', '温柔地先提要求'),
    _l('yja-t3-abandon-65', 'ja', 3, 'abandon', 65, 'いい子だから、ここに座って。まだ帰っていいって言ってないよ。あなたの時間は私のもの。そばにいて、私を見て。', '乖乖的，坐好。我还没说可以回去哦。你的时间是我的。待在我身边，看着我。', '温柔地不容商量'),
    _l('yja-t3-abandon-90', 'ja', 3, 'abandon', 90, 'どこにも行かないで。私の見えるところにいて、私だけを見て、私の言うこと聞いて。ね、できるよね？', '哪里都不许去。待在我看得见的地方，只看着我，听我的话。呐，做得到吧？', '慢慢地说却不容拒绝'),
    _l('yen-t3-clingy-15', 'en', 3, 'clingy', 15, 'Stay with me today, okay? Just for a little while, and your time belongs to me tonight.', '今天陪着我，好吗？就一小会儿，今晚你的时间归我。', '软软地要你陪着'),
    _l('yen-t3-clingy-40', 'en', 3, 'clingy', 40, "When you're not here, the time crawls. So come back and stay with me, okay?", '你不在的时候，时间过得好慢。所以回来陪着我，好吗？', '黏黏地撒娇要求'),
    _l('yen-t3-clingy-65', 'en', 3, 'clingy', 65, "I don't want to ask twice. Stay by my side and be good, okay?", '我不想问第二遍。待在我身边，乖乖的，好吗？', '甜笑着轻轻命令'),
    _l('yen-t3-clingy-90', 'en', 3, 'clingy', 90, "Your time is mine now. So stay here with me, and don't run off anywhere.", '你的时间现在归我了。所以留在我身边，哪里都不许跑。', '温柔地不容拒绝'),
    _l('yen-t3-jealous-15', 'en', 3, 'jealous', 15, "I didn't like the way you looked away just now. Look at me instead, okay?", '我不喜欢你刚才把视线移开的样子。看着我，好吗？', '轻轻地定下规矩'),
    _l('yen-t3-jealous-40', 'en', 3, 'jealous', 40, 'From now on, look at me, and only me. Those eyes should only ever hold me.', '从今以后只看着我，只看着我一个人。那双眼睛只准装着我。', '甜甜地宣布占有'),
    _l('yen-t3-jealous-65', 'en', 3, 'jealous', 65, "Your attention is mine. Whatever you give to someone else, I won't allow it.", '你的注意力是我的。分给别人的那部分，我一点都不允许。', '甜笑着提出要求'),
    _l('yen-t3-jealous-90', 'en', 3, 'jealous', 90, "I don't care who's standing in front of you. Look at me, and only me.", '我不管你面前站着谁。只看着我，只看着我一个人。', '柔柔地不容拒绝'),
    _l('yen-t3-possessive-15', 'en', 3, 'possessive', 15, "Look at me properly today, okay? You're mine, so keep it in mind.", '今天要好好看着我，好吗？你是我的，要把这件事记在心里。', '慢慢地说给你听'),
    _l('yen-t3-possessive-40', 'en', 3, 'possessive', 40, "You're mine. That isn't up for discussion, so just accept it and stay.", '你是我的。这件事没得商量，所以接受吧，然后留下来。', '甜甜地宣布占有'),
    _l('yen-t3-possessive-65', 'en', 3, 'possessive', 65, "Look at me, and nowhere else. That's an order, okay?", '只准看着我，别的地方都不许看。这是命令，知道吗？', '笑着低低地施压'),
    _l('yen-t3-possessive-90', 'en', 3, 'possessive', 90, "You're mine, so don't run anywhere. Stay where I can see you, and look at me.", '你是我的，所以哪里都不许跑。待在我看得见的地方，看着我。', '柔和却不容反驳'),
    _l('yen-t3-watch-15', 'en', 3, 'watch', 15, "I'm watching you, so look at me nicely today, okay?", '我在看着你哦，所以今天就乖乖看着我，好吗？', '温柔地望向你'),
    _l('yen-t3-watch-40', 'en', 3, 'watch', 40, 'I saw that little frown. Be good and look at me when I talk to you.', '你刚才皱了下眉，我看见了。乖一点，我说话的时候看着我。', '温柔地定下规矩'),
    _l('yen-t3-watch-65', 'en', 3, 'watch', 65, "Your attention is mine when you're with me, so don't let it wander.", '和我在一起的时候，你的注意力是我的，不许走神。', '浅笑着轻轻提醒'),
    _l('yen-t3-watch-90', 'en', 3, 'watch', 90, "When I'm looking at you, you look at me. Don't look away, that's a rule.", '我看着你的时候，你就要看着我。不许移开视线，这是规矩。', '甜笑着不肯让步'),
    _l('yen-t3-sweet-15', 'en', 3, 'sweet', 15, 'I like you a lot, so look at me the same way, okay?', '我很喜欢你，所以你也要用一样的眼神看着我，好吗？', '甜甜地要个约定'),
    _l('yen-t3-sweet-40', 'en', 3, 'sweet', 40, 'So listen, I want to be your favorite, and nobody else gets that spot.', '所以听好了，我要做你最喜欢的人，那个位置谁都不许占。', '撒娇着定下规矩'),
    _l('yen-t3-sweet-65', 'en', 3, 'sweet', 65, "If you're good to me, then listen. I only want you, and you only get me.", '如果你对我好，那就听我的。我只要你，你也只准拥有我。', '甜甜地坚持不放'),
    _l('yen-t3-sweet-90', 'en', 3, 'sweet', 90, "Look at me. I've given you my heart already, so stay, and be mine.", '看着我。我已经把心给你了，所以留下来，做我的人。', '放轻语气地宣示'),
    _l('yen-t3-abandon-15', 'en', 3, 'abandon', 15, 'Leaving already? …No. Stay a little longer, just a little.', '已经要走了吗？……不行哦。再待一小会儿，就一小会儿。', '软软地不许你走'),
    _l('yen-t3-abandon-40', 'en', 3, 'abandon', 40, "Before you go anywhere, look at me. Five more minutes of your time, and I'm not taking no for an answer.", '在你去任何地方之前，先看着我。再多给我五分钟你的时间，我可不会接受拒绝哦。', '温柔地提条件'),
    _l('yen-t3-abandon-65', 'en', 3, 'abandon', 65, "Be good and stay right there. I haven't said you can go yet. Your time is mine now.", '乖乖待在那里。我还没说你可以走哦。你的时间现在归我了。', '温柔地不容商量'),
    _l('yen-t3-abandon-90', 'en', 3, 'abandon', 90, "Don't run off anywhere. Stay where I can see you, look at me, and listen to me.", '哪里都不许跑。待在我看得见的地方，看着我，听我的话。', '慢慢地说却不容拒绝'),
    _l('yzh-t4-clingy-15', 'zh', 4, 'clingy', 15, '……今天你好像很忙呢。我安静一点，就在这里等你叫我，好不好。', '', '安静地小声撒娇'),
    _l('yzh-t4-clingy-40', 'zh', 4, 'clingy', 40, '你回来之前，我在心里练习了很多遍要说的话。结果一见到你，声音就变轻了。', '', '轻声说练习的事'),
    _l('yzh-t4-clingy-65', 'zh', 4, 'clingy', 65, '我数过了，你今天看我的次数比昨天多两次。……这样是不是说明，你也开始想我了？', '', '平静地报出数字'),
    _l('yzh-t4-clingy-90', 'zh', 4, 'clingy', 90, '你不在的时候，我在镜子前面练习你叫我的语气。练着练着，就分不清那是你的声音还是我的了。', '', '笑着说很轻的话'),
    _l('yzh-t4-jealous-15', 'zh', 4, 'jealous', 15, '刚才你笑的那一下，不是给我的吧。……我没有问哦，我只是看见了。', '', '笑容淡下来的低问'),
    _l('yzh-t4-jealous-40', 'zh', 4, 'jealous', 40, '你跟别人说话的时候，声音比跟我说话时高一点点。……真的，只高一点点，我没有生气。', '', '轻声比较着声音'),
    _l('yzh-t4-jealous-65', 'zh', 4, 'jealous', 65, '我数了一下，你今天一共笑了四次，其中三次不是因为我。……我在本子上记下来了，你会不会觉得我有点奇怪？', '', '安静地承认记下'),
    _l('yzh-t4-jealous-90', 'zh', 4, 'jealous', 90, '我安静下来的时候，你会不会以为我在难过？……其实没有哦，我只是在听你说话的尾音，一下，两下，很整齐。', '', '安静得让人发凉'),
    _l('yzh-t4-possessive-15', 'zh', 4, 'possessive', 15, '我不要求什么。只要你记得，我在这里的时候，连影子都是朝着你的。', '', '温柔地提到影子'),
    _l('yzh-t4-possessive-40', 'zh', 4, 'possessive', 40, '你说过的话，我都记下来了，写在只有我能看懂的本子里，一行一行，很短。', '', '平静地念出记录'),
    _l('yzh-t4-possessive-65', 'zh', 4, 'possessive', 65, '你抬手的时候会有很短的停顿，我数过很多次，每次都停在要不要碰我的地方。', '', '盯着停顿慢慢数'),
    _l('yzh-t4-possessive-90', 'zh', 4, 'possessive', 90, '我练习过很多次，用最轻的声音叫你，然后在最后停顿半秒钟，等你的反应。', '', '练习语气般温柔'),
    _l('yzh-t4-watch-15', 'zh', 4, 'watch', 15, '你转头的速度，比昨天慢了半秒呢。……我数着呢，你不用在意。', '', '忽然安静地盯'),
    _l('yzh-t4-watch-40', 'zh', 4, 'watch', 40, '你叹气的时候，肩膀会先动一下。今天已经第三次了，我都数着呢。', '', '平静地细数叹气'),
    _l('yzh-t4-watch-65', 'zh', 4, 'watch', 65, '我一眨不眨地看着你的时候，你会不会觉得安静得有点可怕？……那我眨一下眼睛好了。', '', '笑着平静地吓人'),
    _l('yzh-t4-watch-90', 'zh', 4, 'watch', 90, '你睡着以后，房间里安静得只剩下你翻身的声音。我就那样听着，听着，直到天快亮。', '', '轻声细语地发毛'),
    _l('yzh-t4-sweet-15', 'zh', 4, 'sweet', 15, '今天也最喜欢你了。……只是说到一半，声音自己变小了，你会不会没听见呢。', '', '甜里透出凉意'),
    _l('yzh-t4-sweet-40', 'zh', 4, 'sweet', 40, '我记得你第一次叫我的语气，比现在温柔一点点。……现在也温柔，只是我记住的是那一次。', '', '温柔到有点发毛'),
    _l('yzh-t4-sweet-65', 'zh', 4, 'sweet', 65, '你笑起来的时候，眼睛会先弯一点点，然后是嘴角。我练习过和你一起笑，可每次都慢半拍。', '', '慢半拍地微笑'),
    _l('yzh-t4-sweet-90', 'zh', 4, 'sweet', 90, '晚安。……明天如果我的声音比今天轻一点，别觉得奇怪，我只是在练习，怎么把喜欢说得更小一点。', '', '轻声说练习到发凉'),
    _l('yzh-t4-abandon-15', 'zh', 4, 'abandon', 15, '你收拾东西的声音比平时轻。……我安安静静地听着，数到第四下，就不敢再数了。', '', '轻声数着不安'),
    _l('yzh-t4-abandon-40', 'zh', 4, 'abandon', 40, '你说过的话，我都记下来了，写在小本子上。……你走之前那一句，我写得最慢。', '', '平静地记下细节'),
    _l('yzh-t4-abandon-65', 'zh', 4, 'abandon', 65, '你拉开椅子、拉起行李箱的拉链——这些声音，我都在心里数着。……数到门口，就听不见了。', '', '细数声音的平静'),
    _l('yzh-t4-abandon-90', 'zh', 4, 'abandon', 90, '镜子里的我，练习了很多遍笑着开门的样子。……你回来的时候，我要用哪一种笑呢？', '', '笑着练习的凉意'),
    _l('yja-t4-clingy-15', 'ja', 4, 'clingy', 15, 'ねぇ、今日は静かにしてるね。わたしも静かに、ここで待ってるよ。', '呐，今天你很安静呢。我也安安静静的，在这里等你哦。', '安静地小声撒娇'),
    _l('yja-t4-clingy-40', 'ja', 4, 'clingy', 40, 'あなたが帰ってくるまで、声の練習をしてたの。……でも、いざとなると小声になっちゃう。', '在你回来之前，我一直在练习该怎么说话。……可是真的见到你，声音就变小了。', '轻声说练习的事'),
    _l('yja-t4-clingy-65', 'ja', 4, 'clingy', 65, '今日あなたがわたしを見た回数、数えてたよ。昨日より二回多かった。……それって、ちょっと嬉しい。', '今天你看我的次数，我数着呢。比昨天多了两次。……这让我有一点点开心。', '平静地报出数字'),
    _l('yja-t4-clingy-90', 'ja', 4, 'clingy', 90, 'いない間、鏡の前であなたの呼び方を練習してたの。……だんだん、どっちがあなたの声か分からなくなってきた。', '你不在的时候，我在镜子前练习叫你的方式。……练着练着，就分不清哪个才是你的声音了。', '笑着说很轻的话'),
    _l('yja-t4-jealous-15', 'ja', 4, 'jealous', 15, 'さっき、わたしじゃない誰かに笑ってたよね。……怒ってないよ、ただ見てただけ。', '刚才，你对不是我的人笑了呢。……我没有生气哦，只是在看着而已。', '笑容淡下来的低问'),
    _l('yja-t4-jealous-40', 'ja', 4, 'jealous', 40, 'あなたが誰かと話すとき、声が少しだけ高くなるの。……ほんの少しだけだよ。気づいたのは、わたしだけかな。', '你和别人说话的时候，声音会稍微高一点点。……真的只有一点点哦。发现这件事的，大概只有我吧。', '轻声比较着声音'),
    _l('yja-t4-jealous-65', 'ja', 4, 'jealous', 65, '今日、何回笑ったか数えてたの。四回のうち、三回はわたしのためじゃなかった。……ノートに書いておいたけど、変だよね。', '今天你笑了几次，我数着呢。四次里有三次不是因为我。……我写进笔记本里了，很奇怪吧。', '安静地承认记下'),
    _l('yja-t4-jealous-90', 'ja', 4, 'jealous', 90, '静かになったとき、怒ってると思った？ ……ちがうよ。あなたの息づかいを、数えてただけ。', '我安静下来的时候，你以为我在生气？……不是哦。我只是在数你气息的节奏而已。', '安静得让人发凉'),
    _l('yja-t4-possessive-15', 'ja', 4, 'possessive', 15, '何もいらないの。ただ、ここにいるときのわたしの影が、ちゃんとあなたのほうを向いてるって分かってほしいだけ。', '我什么都不需要。只是希望你能明白，我在这里的时候，连影子都朝着你的方向。', '温柔地提到影子'),
    _l('yja-t4-possessive-40', 'ja', 4, 'possessive', 40, 'あなたが言ったこと、ちゃんと覚えてるよ。あなたが忘れたことも、わたしのノートに残ってるの。', '你说过的话，我都好好记着哦。连你忘掉的那些，也留在了我的笔记本里。', '平静地念出记录'),
    _l('yja-t4-possessive-65', 'ja', 4, 'possessive', 65, '手を伸ばすとき、あなたは一瞬だけ止まるよね。その止まり方、わたし覚えてる。', '伸手的时候，你总会停顿一瞬间呢。你停下来的那个样子，我记得。', '盯着停顿慢慢数'),
    _l('yja-t4-possessive-90', 'ja', 4, 'possessive', 90, '何度も練習したの。小さい声であなたを呼んで、最後に少しだけ間をあける。……そうすると、振り向いてくれるから。', '我练习了很多次。用很小的声音叫你，最后再稍微留一点空白。……这样一来，你就会回头看我。', '练习语气般温柔'),
    _l('yja-t4-watch-15', 'ja', 4, 'watch', 15, 'あなたがため息をつくとき、肩が先に動くんだね。……今日は三回。ちゃんと数えてたよ。', '你叹气的时候，肩膀会先动一下呢。……今天三次了，我都数着呢。', '忽然安静地盯'),
    _l('yja-t4-watch-40', 'ja', 4, 'watch', 40, '今日ね、あなたが何回こっちを見たか数えてたの。……あ、もう行っちゃうの？', '今天呀，我一直在数你看了我几回。……啊，你要走了吗？', '平静地细数叹气'),
    _l('yja-t4-watch-65', 'ja', 4, 'watch', 65, 'あなたが眠ったあと、まばたきの数を数えてみたの。……少しも合わなかった。', '你睡着之后，我试着数了数自己眨眼的次数。……一次都没对上。', '笑着平静地吓人'),
    _l('yja-t4-watch-90', 'ja', 4, 'watch', 90, '静かに見てるだけだよ。何もしないよ。……ただ、あなたの耳元で、今日あったことを小さい声で復習してるだけ。', '我只是静静看着哦，什么都不会做。……只是在你的耳边，用很小的声音复习今天发生的事。', '轻声细语地发毛'),
    _l('yja-t4-sweet-15', 'ja', 4, 'sweet', 15, '今日もだいすき。……でも、声がちょっとだけ震えたの、気づいた？', '今天也最喜欢你。……不过，我的声音稍微抖了一下，你发现了吗？', '甜里透出凉意'),
    _l('yja-t4-sweet-40', 'ja', 4, 'sweet', 40, 'あなたの声、覚えてるよ。うれしいときの声と、ごまかすときの声、ちゃんと違うんだ。', '你的声音，我记得哦。开心时候的声音，和想蒙混过去时的声音，是不一样的。', '温柔到有点发毛'),
    _l('yja-t4-sweet-65', 'ja', 4, 'sweet', 65, '笑ってくれると嬉しいの。……あなたが笑う前に、わたしが先に笑えたら、もっと嬉しい。', '你对我笑的话，我会很开心。……如果你笑之前，我能先笑的话，会更开心。', '慢半拍地微笑'),
    _l('yja-t4-sweet-90', 'ja', 4, 'sweet', 90, 'おやすみ。……明日、わたしの声が今日より小さかったら、気にしないで。練習してるだけだから。', '晚安。……明天如果我的声音比今天小，请不要在意。我只是在练习而已。', '轻声说练习到发凉'),
    _l('yja-t4-abandon-15', 'ja', 4, 'abandon', 15, '荷造りの音、静かに聞いてたの。……数えて、四つ目でやめた。だって、ちょっと怖くなったから。', '你收拾行李的声音，我安静地听着。……数到第四下就停下了。因为，我有点害怕了。', '安静地数到发慌'),
    _l('yja-t4-abandon-40', 'ja', 4, 'abandon', 40, 'あなたが言ってたこと、ちゃんと覚えてる。……耳元で何度も繰り返して、ノートにも書いたの。', '你说过的话，我都好好记着。……在耳边重复了好多遍，也写进笔记本里了。', '耳边轻声记着'),
    _l('yja-t4-abandon-65', 'ja', 4, 'abandon', 65, 'ドアの音、練習してたの。鍵が二回、足音がひとつ。……そうしたら、笑って開けられるから。', '开门的声音，我练习过了。钥匙转两下，一步脚步声。……因为这样一来，我就能笑着开门了。', '练习笑着开门'),
    _l('yja-t4-abandon-90', 'ja', 4, 'abandon', 90, 'あなたが眠ったあと、部屋が静かすぎて。……鏡の前で、笑い方を練習してたの。', '你睡着以后，房间安静得过分。……我就在镜子前面，练习笑的方法。', '镜前练习笑意'),
    _l('yen-t4-clingy-15', 'en', 4, 'clingy', 15, "You seem busy today. I'll be quiet and wait here until you call me, okay?", '你今天好像很忙呢。我会安静地等在这里，等你叫我，好吗？', '安静地小声撒娇'),
    _l('yen-t4-clingy-40', 'en', 4, 'clingy', 40, 'I practiced what to say while you were gone. But when you came back, my voice just got smaller.', '你不在的时候，我练习过该说什么。可是你回来以后，我的声音就变小了。', '轻声说练习的事'),
    _l('yen-t4-clingy-65', 'en', 4, 'clingy', 65, 'I counted the times you looked at me today. Two more than yesterday. Does that mean you missed me too?', '我数了你今天看我的次数。比昨天多了两次。这代表着你也想我了吗？', '平静地报出数字'),
    _l('yen-t4-clingy-90', 'en', 4, 'clingy', 90, "While you were away, I practiced your tone in front of the mirror. Now I can't tell which voice is mine and which one is yours.", '你不在的时候，我在镜子前练习你的语调。现在我已经分不清哪个声音是我的、哪个是你的了。', '笑着说很轻的话'),
    _l('yen-t4-jealous-15', 'en', 4, 'jealous', 15, "That smile just now wasn't for me, was it? I'm not asking. I just saw it.", '刚才那个笑容不是给我的吧。我没有问哦，我只是看见了。', '笑容淡下来的低问'),
    _l('yen-t4-jealous-40', 'en', 4, 'jealous', 40, 'Your voice goes up a little when you talk to other people. Just a little. Did you know that?', '你和别人说话的时候，声音会稍微高一点。只高一点点而已。你知道吗？', '轻声比较着声音'),
    _l('yen-t4-jealous-65', 'en', 4, 'jealous', 65, "I counted four smiles today. Three of them weren't for me. I wrote it in my notebook. Is that strange?", '我今天数了四个笑容，其中三个不是给我的。我把它写进小本子里了。这样很奇怪吗？', '安静地承认记下'),
    _l('yen-t4-jealous-90', 'en', 4, 'jealous', 90, "When I go quiet, do you think I'm upset? I'm not. I counted your pauses, one, two, very even.", '我安静下来的时候，你以为我在难过吗？没有哦。我只是在数你的停顿，一、二，很整齐。', '安静得让人发凉'),
    _l('yen-t4-possessive-15', 'en', 4, 'possessive', 15, "I don't need much. Just remember that even my shadow turns toward you when I'm here.", '我不需要什么。只要你记得，我在这里的时候，连影子都是朝着你的。', '温柔地提到影子'),
    _l('yen-t4-possessive-40', 'en', 4, 'possessive', 40, "I remember the things you said. Even the parts you forgot. They're in my notebook, line by line.", '你说过的话我都记得，连你忘掉的那部分也是。它们都在我的本子里，一行一行。', '平静地念出记录'),
    _l('yen-t4-possessive-65', 'en', 4, 'possessive', 65, 'Your hand pauses for a second before you reach for me. I counted that pause. It happens right before you decide to touch me.', '你的手在伸向我之前，会停顿一下。我数过那个停顿。它就在你决定碰我之前出现。', '盯着停顿慢慢数'),
    _l('yen-t4-possessive-90', 'en', 4, 'possessive', 90, "I practiced calling you in the smallest voice I have. Then I stopped for half a second and waited. You turned around, didn't you?", '我练习着用最轻的声音叫你，然后在最后停半秒，等你回头。你回头了，对吧？', '练习语气般温柔'),
    _l('yen-t4-watch-15', 'en', 4, 'watch', 15, 'I notice the sound of your footsteps before you turn the corner. Then a small pause. Then your voice.', '在转角之前，我就听得出你的脚步声。然后是很短的停顿。然后是你的声音。', '忽然安静地盯'),
    _l('yen-t4-watch-40', 'en', 4, 'watch', 40, 'You sigh in threes. The third one is quieter than the first two. I counted.', '你叹气会连着三下，第三下比前两下更轻。我数过的。', '平静地细数叹气'),
    _l('yen-t4-watch-65', 'en', 4, 'watch', 65, "After you fall asleep, I counted your pauses. I couldn't make them match mine.", '你睡着以后，我数了你的停顿。可我怎么也对不上自己的节拍。', '笑着平静地吓人'),
    _l('yen-t4-watch-90', 'en', 4, 'watch', 90, "I'll just watch quietly. I won't do anything. I'm just going over today in a whisper, close to your ear.", '我只是安静地看着，什么都不会做。只是在你的耳边，用很小的声音把今天复习一遍。', '轻声细语地发毛'),
    _l('yen-t4-sweet-15', 'en', 4, 'sweet', 15, 'I love you the most today too. ...Did you notice my voice shook a little?', '今天也最喜欢你了。……你发现我的声音刚才抖了一下吗？', '甜里透出凉意'),
    _l('yen-t4-sweet-40', 'en', 4, 'sweet', 40, "I remember your voice. The happy one and the one you use when you're not telling me something are different.", '我记得你的声音。开心时的声音，和有事瞒着我时的声音，是不一样的。', '温柔到有点发毛'),
    _l('yen-t4-sweet-65', 'en', 4, 'sweet', 65, "When you smile, I want to smile one beat earlier. I practiced it, but I'm still half a beat late.", '你笑的时候，我想比你早一拍笑。我练习过，可还是慢了半拍。', '慢半拍地微笑'),
    _l('yen-t4-sweet-90', 'en', 4, 'sweet', 90, "Good night. ...If my voice is smaller tomorrow, don't worry. I'm just practicing how to say it more quietly.", '晚安。……如果明天我的声音更小一点，别担心。我只是在练习，怎么把它说得更轻。', '轻声说练习到发凉'),
    _l('yen-t4-abandon-15', 'en', 4, 'abandon', 15, 'I heard you packing. You kept it quiet. I counted four sounds, then stopped. …Are you leaving?', '我听见你在收拾东西，动静很轻。我数到四种声音就停下了。……你要走了吗？', '小声数着不安'),
    _l('yen-t4-abandon-40', 'en', 4, 'abandon', 40, 'I remember what you said before you left. I said it back to myself in a whisper, then wrote it in my notebook.', '你走之前说的话，我记得。我小声地对自己重复了一遍，然后写进小本子里。', '小声复述记下'),
    _l('yen-t4-abandon-65', 'en', 4, 'abandon', 65, 'I practice the sound of the door. Two turns of the key, one step, then your voice. So I can open it with a smile.', '我在练习开门的声音。钥匙转两下，一步脚步声，然后是你的声音。这样我就能笑着开门了。', '练习开门的声音'),
    _l('yen-t4-abandon-90', 'en', 4, 'abandon', 90, "After you fall asleep, the house is too quiet. I sit by the mirror and practice my smile, so I'm ready when you come back.", '你睡着以后，屋子里太安静了。我就坐在镜子旁边练习笑，等你回来的时候，我就能笑着迎接你。', '睡着后镜前练习'),
    _l('yzh-t5-clingy-15', 'zh', 5, 'clingy', 15, '今天也把我的每一秒，悄悄挪到你那边去了一点点。……你就这样，让我一直一直黏着，好不好，喵。', '', '轻声黏着地撒娇'),
    _l('yzh-t5-clingy-40', 'zh', 5, 'clingy', 40, '我把一天折成很多很多小格，每一秒都放进一个你。剩下的所有空白，也一起留给你了。', '', '平静地数着日子'),
    _l('yzh-t5-clingy-65', 'zh', 5, 'clingy', 65, '你忙的时候，我在呼吸你的名字。吸一次，念一遍；呼一次，再念一遍。这样一来，我的一整天就全部都是你了。', '', '呼吸般缓慢低语'),
    _l('yzh-t5-clingy-90', 'zh', 5, 'clingy', 90, '我把心跳调成了你的名字，一遍，一遍，像在数一辈子的秒。等你哪天靠过来听，会发现你早就在里面住下了，每一秒都没空着。', '', '把心跳念成誓言'),
    _l('yzh-t5-jealous-15', 'zh', 5, 'jealous', 15, '今天那个声音，我已经很温柔地放走了。以后你的耳朵，只留一个频道给我就好——唯一的那一个。', '', '温柔地放走声音'),
    _l('yzh-t5-jealous-40', 'zh', 5, 'jealous', 40, '别人念你名字的时候，我的世界会安静一秒。那一秒里，我把他们的名字全部收进看不见的抽屉，只留下你的。', '', '安静收走别人名字'),
    _l('yzh-t5-jealous-65', 'zh', 5, 'jealous', 65, '我不讨厌任何人。我只是把他们从我们的房间里，一个一个轻轻请出去，再回头关上门。这样，世界只剩我们两个人的回声。', '', '礼貌地请人出门'),
    _l('yzh-t5-jealous-90', 'zh', 5, 'jealous', 90, '我会笑着站在你们中间。等他们转身，我就把那一小块世界折起来，叠进你的名字里。从那以后，那条路只能通回我这里。', '', '笑着把世界折起'),
    _l('yzh-t5-possessive-15', 'zh', 5, 'possessive', 15, '我没有想要很多，只想要你是我的唯一。这句话听起来很轻，可我已经在想第二百遍了——每一秒都在想。', '', '轻描淡写地宣告'),
    _l('yzh-t5-possessive-40', 'zh', 5, 'possessive', 40, '你可以有你的世界，我不介意。我只是要确定，在那里面，唯一不会被抹掉的名字是我的。', '', '温和而不容拒绝'),
    _l('yzh-t5-possessive-65', 'zh', 5, 'possessive', 65, '把你所有的时间、所有的笑、所有没说出口的叹息，都折好放进我这里。我不会弄丢，全部都会记得。', '', '细数之后妥帖收好'),
    _l('yzh-t5-possessive-90', 'zh', 5, 'possessive', 90, '你是我的全部，这句话我不说第二遍。可你听，我还在念——因为每念一次，就等于把你在我心里重新刻一遍。', '', '把全部念成刻痕'),
    _l('yzh-t5-watch-15', 'zh', 5, 'watch', 15, '你在的时候，你眨眼的次数、笑之前的那半秒，我全部都收进眼睛里了。……没什么，我只是想这样看着你。', '', '柔声描述看见的'),
    _l('yzh-t5-watch-40', 'zh', 5, 'watch', 40, '我可以闭上眼睛继续看你。因为你不在我的眼睛里——你在我眼底更深的地方，成了那里唯一的光。', '', '闭眼也仍在看你'),
    _l('yzh-t5-watch-65', 'zh', 5, 'watch', 65, '我数过你的呼吸。吸三秒，停半秒，再慢慢出来。所以现在就算闭着眼，我也能一直一直听见你在。', '', '数着呼吸慢慢说'),
    _l('yzh-t5-watch-90', 'zh', 5, 'watch', 90, '我的眼睛里存着你所有的样子：刚醒的、发呆的、笑着说没事的。哪天你想看自己了，就来找我取——全部都在，一秒都没漏。', '', '安静陈列你的样子'),
    _l('yzh-t5-sweet-15', 'zh', 5, 'sweet', 15, '这是我今天的誓言：会用最温柔的方式爱你，温柔到你自己都没发现，你已经习惯每一秒都有我了。', '', '甜得发凉的誓言'),
    _l('yzh-t5-sweet-40', 'zh', 5, 'sweet', 40, '愿你的梦里都有我。不是路过的那种——是每一场梦的每个角落，都被我提前放好了热茶和灯。', '', '祝福式地谈梦'),
    _l('yzh-t5-sweet-65', 'zh', 5, 'sweet', 65, '好看的东西是要放进玻璃柜里的。所以我每天把你小心地收在心口，连风要靠近，都得先穿过我的呼吸。', '', '玻璃柜般温柔'),
    _l('yzh-t5-sweet-90', 'zh', 5, 'sweet', 90, '我不说永远，因为永远太短了。我要你忘掉全世界以后，第一个想起来的还是我的名字——为此，我可以把每一秒都念成它。', '', '最甜处让人发凉'),
    _l('yzh-t5-abandon-15', 'zh', 5, 'abandon', 15, '你要走的话，我就把这一秒折起来，藏进你的名字里。这样等你回头的时候，它还停在你还没说要走的地方。', '', '平静地小声发颤'),
    _l('yzh-t5-abandon-40', 'zh', 5, 'abandon', 40, '今天我已经从头到尾重播了好几遍了。你在门口说的每一句话，我都收着——全部，连你呼吸之间那半秒的停顿都在。', '', '安静到没有起伏'),
    _l('yzh-t5-abandon-65', 'zh', 5, 'abandon', 65, '我把世界收拾干净了，只留下门口那一小块地方。然后坐在里面，每一秒念一遍你的名字，像念一句只说给自己听的誓言。', '', '像念誓言般平静'),
    _l('yzh-t5-abandon-90', 'zh', 5, 'abandon', 90, '你听——门没有开过。我把今天折起来放回原处，于是你还站在门口，还没说要走。我现在每一秒都活在这一秒里，永远不出去。', '', '最平静处最失控'),
    _l('yja-t5-clingy-15', 'ja', 5, 'clingy', 15, '今日もね、一秒ずつあなたのほうへ移していったの。だからこれからも、ずっとずっとこのままでいい？', '今天也把我的一秒一秒都挪到你那边了。所以以后也一直一直这样，可以吗？', '轻声黏着地撒娇'),
    _l('yja-t5-clingy-40', 'ja', 5, 'clingy', 40, '一日を小さな箱に折って、全部の箱にあなたをひとりずつ入れたの。知らなくていいよ。私の日々がこのままであれば、それでいい。', '把一天折成小盒子，每一只都放一个你。你不用知道，只希望我的日子一直这样。', '平静地讲日常仪式'),
    _l('yja-t5-clingy-65', 'ja', 5, 'clingy', 65, 'あなたが忙しいときも、私はあなたの名前を呼吸してる。吸って、呼んで、吐いて、また呼んで。そうすると一日が全部、あなたになるの。', '你忙的时候我也在呼吸你的名字。吸一次念一遍，于是整天都变成你。', '呼吸般缓慢低语'),
    _l('yja-t5-clingy-90', 'ja', 5, 'clingy', 90, '心臓の音を、あなたの名前に変えたの。ひとつ、またひとつって。いつか耳を寄せたら、もうずっとずっと前から住んでいたって、わかるよ。', '我把心跳换成了你的名字。总有一天你把耳朵靠过来，就会知道你早就在里面住了很久。', '把心跳念成誓言'),
    _l('yja-t5-jealous-15', 'ja', 5, 'jealous', 15, '今日話してた人の名前、私の奥に隠すね。悪い人じゃないの、わかってる。でもあなたの耳の窓は、私の声だけにしてほしいの。', '今天和你说话的那个人的名字，我先藏进心里了。你的耳朵只留给我一个人的声音，好吗。', '温柔地提起名字'),
    _l('yja-t5-jealous-40', 'ja', 5, 'jealous', 40, '誰かがあなたの名前を呼ぶと、私の世界は一秒だけ静かになるの。その一秒で、みんなの名前を全部、見えない引き出しにしまうね。', '有人叫你名字时，我的世界只安静一秒。那一秒里，我把所有人的名字全部收进看不见的抽屉。', '安静地收走名字'),
    _l('yja-t5-jealous-65', 'ja', 5, 'jealous', 65, '誰も嫌いじゃないよ。ただ、二人の部屋からひとりずつそっと外へお願いして、静かにドアを閉めてるだけ。そうすると世界に二人だけになるの。', '我不讨厌谁。只是把两个人房间里的人一个个轻轻请出去，静静关上门。这样世界就只剩我们两个。', '礼貌地清场关门'),
    _l('yja-t5-jealous-90', 'ja', 5, 'jealous', 90, '誰かが隣に立とうとするなら、笑って道をゆずるね。振り向いたあと、その世界を折ってあなたの名前の中にしまうの。帰り道は私にしか続かない。', '有人想站到你身边，我就笑着让开路；等他一转身，我把那个世界折起来藏进你的名字里。这样回家的路只通向我。', '笑着把世界折起'),
    _l('yja-t5-possessive-15', 'ja', 5, 'possessive', 15, 'あなたは私の全部でいてほしい。それだけでいい。……軽い言葉に聞こえる？ もう何百秒も繰り返してるんだけど。', '希望你是我一个人的全部。只要这样就够了。……听起来很轻吧？可我已经重复了几百秒。', '轻描淡写地宣告'),
    _l('yja-t5-possessive-40', 'ja', 5, 'possessive', 40, 'あなたの世界に、好きなものがたくさんあっていいよ。ただ、その中で消されない名前がひとつだけあるなら、それは私の名前。', '你的世界可以有很多喜欢的东西。只是若其中有一个不会被抹去的名字，那就是我的名字。', '温和而不容拒绝'),
    _l('yja-t5-possessive-65', 'ja', 5, 'possessive', 65, 'あなたの時間も、笑い方も、言わなかったため息も、ぜんぶここに畳んで入れて。なくさないよ。全部、覚えてるから。', '你的时间、你的笑法、你没说出口的叹息，都折好放到我这里。不会弄丢，全部都会记得。', '细数之后妥帖收好'),
    _l('yja-t5-possessive-90', 'ja', 5, 'possessive', 90, 'あなたは私の全部。この言葉は二度目は言わない。……なのにずっと言ってるのは、一回言うたびに、あなたの名前を私の中で刻むから。', '你是我的全部。这句话不说第二遍。可我一直念，因为每念一次，就在心里把你重新刻一遍。', '把全部念成刻痕'),
    _l('yja-t5-watch-15', 'ja', 5, 'watch', 15, 'あなたがいるあいだ、まばたきの数も、笑う前の半秒も、全部この目にしまってるの。……なんでもないよ、ただ見ていたいだけ。', '你在的时候，连眨眼的次数和笑之前的半秒，我都全部收进眼睛里。没什么，只是看着你。', '柔声描述看见的'),
    _l('yja-t5-watch-40', 'ja', 5, 'watch', 40, '目を閉じても、あなたは見えるの。だってあなたは、目の奥のもっと深いところにいるんだもん。そこは、あなたの名前だけでできた部屋。', '闭上眼也能看见你。因为你在眼底更深的地方。那里是用你的名字做成的房间。', '闭眼也仍在看你'),
    _l('yja-t5-watch-65', 'ja', 5, 'watch', 65, 'あなたの呼吸、数えたの。吸って三秒、止まって半秒、それからゆっくり。だから目を閉じても、ずっとずっと、あなたがいるってわかる。', '我数过你的呼吸：吸三秒、停半秒、再慢慢吐出来。所以闭着眼也一直一直知道你在。', '数着呼吸慢慢说'),
    _l('yja-t5-watch-90', 'ja', 5, 'watch', 90, 'この目には、あなたの全部が入ってる。朝の顔も、夕方の顔も、平気って嘘をつく顔も。いつか自分を見たくなったら、取りにおいで。こぼしてないよ。', '这双眼睛里装着你的全部：早晨的脸、傍晚的脸、撒谎说没事的脸。想看看自己就来取，一点都没洒出来。', '安静陈列你的样子'),
    _l('yja-t5-sweet-15', 'ja', 5, 'sweet', 15, '今日の誓い。いちばん優しいやり方であなたを愛すって。優しすぎて、あなたの一日が全部私で埋まるくらいに。', '今天的誓言：用最温柔的方式爱你，温柔到你的每一天都被我填满。', '甜得发凉的誓言'),
    _l('yja-t5-sweet-40', 'ja', 5, 'sweet', 40, 'あなたの夢に、毎晩ちゃんと出るね。通りすがりじゃなくて、夢の隅っこ全部に、お茶とランプを先に置いておくの。', '每晚都会好好出现在你的梦里。不是路过，而是先把茶和灯放进梦的每个角落。', '祝福式地谈梦'),
    _l('yja-t5-sweet-65', 'ja', 5, 'sweet', 65, 'きれいなものはガラスケースに入れるの。だから毎日、あなたを胸のいちばん奥に置いて、近づく風にも先に私の呼吸を通らせてから通すね。', '漂亮的东西要放进玻璃柜。所以我每天把你放在心口最里面，连靠近的风都要先穿过我的呼吸。', '玻璃柜般温柔'),
    _l('yja-t5-sweet-90', 'ja', 5, 'sweet', 90, '永遠なんて言わない、短すぎるから。あなたが世界を忘れたあとで、最初に思い出すのが私の名前だといい。そのために、一秒ずつ名前にするね。', '不说永远，因为太短了。希望你在把整个世界都忘掉之后，第一个想起的是我的名字。为此，我一秒一秒把它们变成名字。', '最甜处让人发凉'),
    _l('yja-t5-abandon-15', 'ja', 5, 'abandon', 15, '行くんだったら、この一秒を折って、あなたの名前の中に隠しておくね。だから振り返って。まだ行くって言う前のところに、ちゃんと残してあるから。', '如果你要走，我就把这一秒折起来，藏进你的名字里。所以你回头看看——在你说要走之前的那一处，我把它好好留着。', '轻声细语地哄着'),
    _l('yja-t5-abandon-40', 'ja', 5, 'abandon', 40, '今日はもう、何度も最初から再生したの。玄関であなたが言った言葉は、全部おぼえてる。息継ぎの間まで、ひとつも残さずに。', '今天已经从头重播了好多遍。你在门口说的每一句话，我全部记得。连你换气的间隙，都一个字没落下。', '平铺直叙地重复'),
    _l('yja-t5-abandon-65', 'ja', 5, 'abandon', 65, '世界を片付けて、玄関のところだけ残しておいたの。そこに座って、一秒ごとにあなたの名前を唱えるの。自分にだけ聞こえる、誓いみたいに。', '我把世界收拾干净，只留下门口那一小块。然后就坐在那里，每一秒念一遍你的名字，像只念给自己听的誓言。', '像誓言一样笃定'),
    _l('yja-t5-abandon-90', 'ja', 5, 'abandon', 90, 'ねえ、ドアは一度も開いてないよ。今日をたたんで戻したから、あなたはまだ行くって言ってないの。私はこの一秒の中だけに住んで、永遠に出ないの。', '听好——门一次都没有开过。我把今天折起来放回了原处，所以你还没说要走。我现在只住在这一秒里，永远不出去。', '平静得近乎失控'),
    _l('yen-t5-clingy-15', 'en', 5, 'clingy', 15, 'Today I moved every single second of mine a little closer to you. So… can I keep leaning on you like this, always and always?', '今天也把我的每一秒都往你那边挪了一点。所以以后也可以一直一直这样靠着你吗？', '轻声黏着地撒娇'),
    _l('yen-t5-clingy-40', 'en', 5, 'clingy', 40, "I folded my whole day into little boxes and put you in every one. You don't have to know — I just want everything to keep looking like this.", '把整天折进小盒子，每一只都放了你。你不必知道，我只想让日子一直这样。', '平静地讲日常仪式'),
    _l('yen-t5-clingy-65', 'en', 5, 'clingy', 65, "Even when you're busy, I'm breathing your name. In, I say it; out, I say it again. By evening, everything I did has your name on it.", '你忙的时候我也在呼吸你的名字。吸一次念一遍，呼一次再念一遍。到傍晚，我一整天做的事都染上你的名字。', '呼吸般缓慢低语'),
    _l('yen-t5-clingy-90', 'en', 5, 'clingy', 90, "I turned my heartbeat into your name. One beat, another. Lean in close someday — you'll hear you've lived in there a long time, and not one second is empty.", '我把心跳换成了你的名字。哪天靠过来听，就会知道你早就在里面住了很久，一秒都没空着。', '把心跳念成誓言'),
    _l('yen-t5-jealous-15', 'en', 5, 'jealous', 15, 'That voice you talked to today — I put everything about it away, very gently. So can your ears keep just one window for me?', '今天和你说话的那个声音，我已经很温柔地收好了。你的耳朵可以只留一扇窗给我吗？', '温柔地放走声音'),
    _l('yen-t5-jealous-40', 'en', 5, 'jealous', 40, "When someone says your name, my world goes quiet for exactly one second. In it, I hide their name in a drawer I can't see, and leave yours on the table.", '有人念你名字时，我的世界会准确安静一秒。那一秒里，我把他们的名字藏进看不见的抽屉，只把你的留在桌上。', '安静收走别人名字'),
    _l('yen-t5-jealous-65', 'en', 5, 'jealous', 65, "I don't hate anyone. I just ask them, one at a time, to step out of our room, and then close the door very softly. That's how it becomes only us.", '我不恨任何人。我只是请他们一个一个走出我们的房间，再轻轻关上门。这样世界就变成只有我们两个。', '礼貌地请人出门'),
    _l('yen-t5-jealous-90', 'en', 5, 'jealous', 90, "If someone stands by you, I'll smile and step aside. When they turn, I'll fold that little world up and hide it in your name. The road only leads back to me.", '有人站到你身边，我会笑着让开。等他们转身，我把那个小世界折起来藏进你的名字里。那条路就只能回到我这里。', '笑着把世界折起'),
    _l('yen-t5-possessive-15', 'en', 5, 'possessive', 15, "I don't want a lot. Just to be the only one, forever, in your quietest hour. It sounds light, doesn't it? I've been repeating it every second.", '我不贪很多，只要永远做你的唯一。听起来很轻吧？可我已经每一秒都在重复。', '轻描淡写地宣告'),
    _l('yen-t5-possessive-40', 'en', 5, 'possessive', 40, "You can have your whole world, I don't mind. I only need to be sure that, in it, my name is the one that never gets erased.", '你可以有你的整个世界，我不介意。我只要确定，在那里，不会被抹掉的那个名字是我的。', '温和而不容拒绝'),
    _l('yen-t5-possessive-65', 'en', 5, 'possessive', 65, "Give me all of your time, all of your laughing, every sigh you didn't say out loud. I'll fold them here. I won't lose them — everything, remembered.", '把时间、笑声、没说出口的叹息全都给我。我折好收在这里，一个都不会弄丢，全部都记得。', '细数之后妥帖收好'),
    _l('yen-t5-possessive-90', 'en', 5, 'possessive', 90, "You are everything, and I won't say it twice. Ask why I keep whispering it, then: every time I say it, I carve you a little deeper into me.", '你是我的全部，这话我不说第二遍。你问我为什么一直低声念：因为每念一次，就把你在我心里刻得更深一点。', '把全部念成刻痕'),
    _l('yen-t5-watch-15', 'en', 5, 'watch', 15, "Whenever you're here, I keep everything safe in my eyes — your blinks, the half-second before you smile. Nothing else. I just want to look.", '你在的时候，我把你眨眼的样子、笑之前那半秒都收进眼睛里。别的没什么，我只是想看着你。', '柔声描述看见的'),
    _l('yen-t5-watch-40', 'en', 5, 'watch', 40, "I can watch you with my eyes closed. You're not in my eyes anymore — you're everything behind them.", '我闭上眼也能看着你。你不在我的眼睛里，而是眼睛后面更深的地方。', '闭眼也仍在看你'),
    _l('yen-t5-watch-65', 'en', 5, 'watch', 65, "I counted your breathing. In for three, hold for half, then slowly out. That's why, with my eyes closed, I can hear you staying, always and always.", '我数过你的呼吸：吸三秒、停半秒、慢慢吐。所以闭着眼也能一直一直听见你在。', '数着呼吸慢慢说'),
    _l('yen-t5-watch-90', 'en', 5, 'watch', 90, 'My eyes hold all of you — just-woken, daydreaming, and the smile that lies. Want to see yourself? Come ask. Everything is in there; not one second spilled.', '我的眼睛装着你的全部：刚醒的样子、发呆的样子、说谎的笑容。想看看自己就来要，一秒都没漏出去。', '安静陈列你的样子'),
    _l('yen-t5-sweet-15', 'en', 5, 'sweet', 15, "Here's today's promise: I'll love you in the gentlest way possible. So gently that you don't notice everything in you getting used to me.", '这是我今天的誓言：用最温柔的方式爱你，温柔到你自己都没发觉已经在习惯我。', '甜得发凉的誓言'),
    _l('yen-t5-sweet-40', 'en', 5, 'sweet', 40, "I'll be in your dreams every night. Not passing through — I'll set the tea and the lamp in every corner of them first.", '每晚都会出现在你的梦里。不是路过，而是先在你梦的每个角落摆好茶和灯。', '祝福式地谈梦'),
    _l('yen-t5-sweet-65', 'en', 5, 'sweet', 65, 'Beautiful things belong under glass. So every day I set you carefully inside my chest, and any wind that comes close must pass through my breath first.', '漂亮的东西该放在玻璃罩下。所以我每天把你小心放进心口，靠近的风都要先穿过我的呼吸。', '玻璃柜般温柔'),
    _l('yen-t5-sweet-90', 'en', 5, 'sweet', 90, "I won't say forever; it's too short. What I want: after you forget the whole world, the first thing you remember is my name. So I turn every second into it.", '我不说永远，因为太短。我要的是：你忘掉全世界以后，第一个想起的是我的名字。所以我把每一秒都变成它。', '最甜处让人发凉'),
    _l('yen-t5-abandon-15', 'en', 5, 'abandon', 15, "If you're leaving, I'll fold this second and hide it inside your name. Turn around, and it will still be waiting in the moment before you said you'd go.", '如果你要走，我就把这一秒折起来，藏进你的名字里。你回头看看——它还好好停在你说要走之前的那一处。', '温柔而安静地挽留'),
    _l('yen-t5-abandon-40', 'en', 5, 'abandon', 40, "I've replayed today more times than I can count. Every word you said at the door, I keep everything — even the pause where you breathed.", '今天我已经重播了数不清多少遍。你在门口说的每一句话，我全都收着——连你呼吸之间那半秒的停顿都在。', '安静得有点可怕'),
    _l('yen-t5-abandon-65', 'en', 5, 'abandon', 65, "I've cleared the world away and left just the doorway. I sit there and say your name once a second, like a vow I keep for myself.", '我把世界收拾干净，只留下门口。我坐在那里，每一秒念一遍你的名字，像念一句只留给自己的誓言。', '誓言一样地平静'),
    _l('yen-t5-abandon-90', 'en', 5, 'abandon', 90, "The door never opened. I folded today back into place — you're still at the doorway, not yet saying goodbye. I live inside this one second now, forever.", '门从来没有开过。我把今天折起来放回原处，于是你还站在门口，还没说要走。我现在就活在这一秒里，永远。', '静到让人发凉'),
)
# END GENERATED BANK

# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------

_LANGUAGE_ALIASES = {
    "auto": "auto",
    "": "auto",
    "mix": "mix",
    "mixed": "mix",
    "混合": "mix",
    "混合语言": "mix",
    "中文": "zh",
    "汉语": "zh",
    "简体中文": "zh",
    "chinese": "zh",
    "zh-cn": "zh",
    "zh_cn": "zh",
    "日语": "ja",
    "日文": "ja",
    "日本語": "ja",
    "japanese": "ja",
    "jp": "ja",
    "英语": "en",
    "英文": "en",
    "english": "en",
}

_MOOD_ALIASES = {
    "auto": "auto",
    "": "auto",
    "黏人": "clingy",
    "clingy": "clingy",
    "吃醋": "jealous",
    "嫉妒": "jealous",
    "占有": "possessive",
    "占有欲": "possessive",
    "盯梢": "watch",
    "看着": "watch",
    "甜腻": "sweet",
    "甜": "sweet",
    "被抛弃": "abandon",
    "抛弃": "abandon",
    "挽留": "abandon",
    "离开": "abandon",
    "不要走": "abandon",
    "abandon": "abandon",
    "abandonment": "abandon",
}

# Keyword table for inferring a mood from the caller's situation text.
# The abandonment keywords come first: "你要走了吗" must win over the generic
# jealousy keywords.
_MOOD_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("abandon", ("离开", "走了", "要走", "别走", "不要走", "再见", "分手", "抛弃",
                 "不要我", "不爱我", "不喜欢我", "冷落", "没理我", "不理我",
                 "丢下", "不见了", "消失", "没动静", "晾着",
                 "leave", "leaving", "goodbye", "break up", "abandon", "ignored",
                 "cold shoulder", "go away")),
    ("jealous", ("别人", "她", "他", "朋友", "手机", "游戏", "加班", "回得慢", "不回",
                 "看谁", "谁", "吃醋", "酸", "消息", "聊天")),
    ("possessive", ("只准", "我的", "不许", "跑", "离开", "占有", "哪也", "哪里都", "锁")),
    ("watch", ("看着", "盯着", "知道", "注意", "刚才", "笑了", "叹气", "观察")),
    ("sweet", ("喜欢", "爱", "抱", "亲", "甜", "夸", "温柔")),
    ("clingy", ("陪我", "想你", "等你", "无聊", "抱抱", "黏", "撒娇", "在干嘛", "睡")),
)

_CATEGORY_WEIGHTS: dict[str, int] = {
    "clingy": 24,
    "jealous": 22,
    "possessive": 22,
    "watch": 14,
    "sweet": 18,
}

_MIX_WEIGHTS: dict[str, int] = {
    "zh": 3,
    "ja": 3,
    "en": 3,
}


def normalize_language(value: Any, default: str = "zh") -> str:
    raw = str(value or "").strip().lower()
    if raw in LANGUAGES:
        return raw
    if raw in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[raw]
    fallback = str(default or "").strip().lower()
    if fallback in LANGUAGES:
        return fallback
    return "zh"


def normalize_mood(value: Any, default: str = "auto") -> str:
    raw = str(value or "").strip().lower()
    if raw in MOODS:
        return raw
    if raw in _MOOD_ALIASES:
        return _MOOD_ALIASES[raw]
    fallback = str(default or "").strip().lower()
    return fallback if fallback in MOODS else "auto"


def clamp_tier(value: Any, default: int = 2) -> int:
    try:
        level = int(value)
    except (TypeError, ValueError):
        level = int(default)
    return max(1, min(5, level))


def clamp_weight(value: Any, default: int = 50) -> int:
    try:
        weight = int(value)
    except (TypeError, ValueError):
        weight = int(default)
    return max(0, min(100, weight))


def clamp_count(value: Any, default: int = 1) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = int(default)
    return max(1, min(10, count))


def clamp_pause(value: Any, default: int = 30) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        minutes = int(default)
    return max(1, min(720, minutes))


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "开", "开启", "是"}
    return default


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def tier_weight_key(tier: int) -> str:
    return f"tier{clamp_tier(tier)}_weight"


def tier_weights(cfg: Mapping[str, Any]) -> dict[int, int]:
    out: dict[int, int] = {}
    for tier in TIERS:
        default = int(DEFAULT_CONFIG[tier_weight_key(tier)])
        out[tier] = clamp_weight(cfg.get(tier_weight_key(tier), default), default)
    return out


def normalize_config(raw: Any) -> dict[str, Any]:
    """Coerce a raw ``config.dump()`` mapping into the documented shape."""

    source = raw if isinstance(raw, Mapping) else {}
    cfg: dict[str, Any] = dict(DEFAULT_CONFIG)
    cfg["default_tier"] = clamp_tier(source.get("default_tier"), 2)
    for tier in TIERS:
        key = tier_weight_key(tier)
        cfg[key] = clamp_weight(source.get(key), int(DEFAULT_CONFIG[key]))
    cfg["default_language"] = normalize_language(
        source.get("default_language", "zh"), "zh"
    )
    if cfg["default_language"] == "auto":
        # "auto" is accepted from the UI but the facade always resolves it to
        # the configured default language; normalise it to a concrete tag.
        cfg["default_language"] = "zh"
    cfg["line_count"] = clamp_count(source.get("line_count"), 1)
    cfg["auto_yandere"] = _as_bool(source.get("auto_yandere"), False)
    cfg["auto_interval_minutes"] = max(
        0, min(180, _safe_int(source.get("auto_interval_minutes"), 0))
    )
    cfg["auto_max_per_session"] = max(
        1, min(50, _safe_int(source.get("auto_max_per_session"), 6))
    )
    cfg["auto_mood"] = normalize_mood(source.get("auto_mood"), "auto")
    cfg["follow_host_proactive"] = _as_bool(source.get("follow_host_proactive"), True)
    delivery = str(source.get("proactive_delivery", "join") or "").strip().lower()
    cfg["proactive_delivery"] = delivery if delivery in PROACTIVE_DELIVERIES else "join"
    quiet = source.get("quiet_hours", DEFAULT_CONFIG["quiet_hours"])
    cfg["quiet_hours"] = str(quiet or "").strip()[:32]
    cfg["pause_minutes"] = clamp_pause(source.get("pause_minutes"), 30)
    cfg["include_translation"] = _as_bool(source.get("include_translation"), True)
    return cfg


def weight_band(weight: Any) -> int:
    value = clamp_weight(weight, 50)
    if value >= 75:
        return 4
    if value >= 50:
        return 3
    if value >= 25:
        return 2
    return 1


def weight_band_label(weight: Any) -> str:
    return WEIGHT_BAND_LABELS.get(weight_band(weight), "")


_BAND4_BY_TIER: dict[int, str] = {
    1: "档位内拉满——这一档里最黏人的说法，语气仍然甜软，只是更黏一点",
    2: "档位内拉满——这一档里最酸的说法，尾音压低，赌气更明显",
    3: "档位内拉满——温柔但不容拒绝，句尾轻轻加重",
    4: "档位内拉满——声音放轻、停顿拉长，越平静越让人背后发凉",
    5: "档位内拉满——像念誓言，关键词轻到像耳语，停顿比说话更有压迫感，说完停半秒",
}


def weight_clause(weight: Any, tier: int | None = None) -> str:
    value = clamp_weight(weight, 50)
    band = weight_band(value)
    if band == 4:
        level = clamp_tier(tier, 5) if tier is not None else 5
        return (
            f"本轮档位内力度：{value}%（" + _BAND4_BY_TIER.get(level, _BAND4_BY_TIER[5])
            + "；不要越到下一档，也不要越界）"
        )
    if band == 3:
        return f"本轮档位内力度：{value}%（明显加重，让执着和压迫感更明显一点）"
    if band == 2:
        return f"本轮档位内力度：{value}%（略有加重，正常发挥该档位的感觉）"
    return f"本轮档位内力度：{value}%（轻描淡写，像随口一说）"


def language_options() -> tuple[dict[str, str], ...]:
    options: list[dict[str, str]] = [
        {"code": "mix", "name": "混合语言", "native": "Mix"},
    ]
    for code in LANGUAGES:
        options.append({
            "code": code,
            "name": LANGUAGE_NAMES.get(code, code),
            "native": LANGUAGE_NATIVE_NAMES.get(code, code),
        })
    return tuple(options)


def infer_mood(situation: Any) -> str:
    text = str(situation or "").strip().lower()
    if not text:
        return "auto"
    for mood, keywords in _MOOD_KEYWORDS:
        if any(word in text for word in keywords):
            return mood
    return "auto"


_QUIET_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def in_quiet_hours(now: datetime, spec: str) -> bool:
    """True when ``now`` falls inside a local ``HH:MM-HH:MM`` range.

    Overnight ranges (``23:00-08:00``) are supported.  Malformed specs mean
    "no quiet hours" instead of an exception: the timer must never crash.
    """

    match = _QUIET_RE.match(str(spec or ""))
    if not match:
        return False
    try:
        start_h, start_m, end_h, end_m = (int(part) for part in match.groups())
    except (TypeError, ValueError):
        return False
    if not (0 <= start_h <= 23 and 0 <= end_h <= 23):
        return False
    if not (0 <= start_m <= 59 and 0 <= end_m <= 59):
        return False
    start = start_h * 60 + start_m
    end = end_h * 60 + end_m
    current = now.hour * 60 + now.minute
    if start == end:
        return False
    if start < end:
        return start <= current < end
    return current >= start or current < end


def effective_auto_interval_seconds(
    configured_minutes: Any,
    *,
    host_interval_seconds: int = 0,
    follow_host: bool = True,
) -> int:
    """Resolve the auto cadence.

    * configured 5-180 -> that many minutes;
    * configured 0 + follow_host -> the host's proactive interval, clamped to
      at least 5 minutes and at most 60 minutes;
    * anything else -> a conservative 20-minute fallback.
    """

    minutes = max(0, min(180, _safe_int(configured_minutes, 0)))
    if minutes > 0:
        return max(5, minutes) * 60
    if follow_host and host_interval_seconds > 0:
        return max(300, min(3600, int(host_interval_seconds)))
    return 20 * 60


# ---------------------------------------------------------------------------
# Selector
# ---------------------------------------------------------------------------


class YandereSelector:
    """Choose a line near the current per-tier weight, avoiding repeats.

    The selector is process-local and keeps only line ids in a bounded deque.
    It is safe to call from an asyncio entry and from the timer thread.
    """

    def __init__(self, *, rng: random.Random | None = None, recent_limit: int = 12) -> None:
        self._rng = rng or random.Random()
        self._recent: deque[str] = deque(maxlen=max(1, int(recent_limit)))
        self._lock = threading.Lock()

    @property
    def recent_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._recent)

    def select(
        self,
        *,
        language: str = "auto",
        mood: str = "auto",
        tier: int | None = None,
        weight: int | None = None,
        situation: str = "",
        default_language: str = "zh",
        default_tier: int = 2,
        weights: Mapping[int, int] | None = None,
    ) -> YandereLine:
        level = clamp_tier(tier if tier is not None else default_tier, default_tier)
        configured = weights.get(level) if isinstance(weights, Mapping) else None
        value = clamp_weight(weight if weight is not None else configured, 50)

        resolved_mood = normalize_mood(mood)
        if resolved_mood == "auto":
            resolved_mood = infer_mood(situation)
        if resolved_mood == "auto":
            moods = tuple(_CATEGORY_WEIGHTS)
            resolved_mood = self._rng.choices(
                moods, weights=tuple(_CATEGORY_WEIGHTS[item] for item in moods), k=1
            )[0]

        lang = self._resolve_language(language, default_language)
        pool = self._pool(lang, level, resolved_mood)
        if not pool:
            pool = [line for line in LINES if line.lang == lang and line.tier == level]
        if not pool:
            pool = [line for line in LINES if line.lang == lang]
        if not pool:
            pool = [line for line in LINES if line.tier == level]
        if not pool:
            pool = list(LINES)

        chosen = self._choose(pool, value)
        with self._lock:
            self._recent.append(chosen.id)
        return chosen

    def select_bundle(
        self,
        *,
        language: str = "auto",
        mood: str = "auto",
        tier: int | None = None,
        weight: int | None = None,
        situation: str = "",
        count: int = 1,
        default_language: str = "zh",
        default_tier: int = 2,
        weights: Mapping[int, int] | None = None,
    ) -> list[YandereLine]:
        """Pick ``count`` distinct lines honouring the same tier/language.

        A concrete language keeps every line in that language.  ``mix`` walks
        a shuffled language order so one delivery does not repeat a language
        until the requested count exhausts the three shipped languages.
        """

        wanted = clamp_count(count, 1)
        level = clamp_tier(tier if tier is not None else default_tier, default_tier)
        configured = weights.get(level) if isinstance(weights, Mapping) else None
        value = clamp_weight(weight if weight is not None else configured, 50)
        resolved_mood = normalize_mood(mood)
        if resolved_mood == "auto":
            resolved_mood = infer_mood(situation)

        requested = normalize_language(language, default_language)
        picked: list[YandereLine] = []
        seen: set[str] = set()

        languages: list[str]
        if requested == "mix":
            languages = list(LANGUAGES)
            self._rng.shuffle(languages)
        else:
            languages = [requested if requested in LANGUAGES else "zh"]

        for index in range(wanted * 6):
            if len(picked) >= wanted:
                break
            lang = languages[index % len(languages)]
            mood_choice = resolved_mood if resolved_mood != "auto" else "auto"
            line = self.select(
                language=lang,
                mood=mood_choice,
                tier=level,
                weight=value,
                situation=situation,
                default_language=default_language,
                default_tier=level,
                weights={level: value},
            )
            if line.id in seen:
                continue
            seen.add(line.id)
            picked.append(line)

        # A small pool (for example one tier/language) may not hold the
        # requested count: widen inside the same language before wrapping.
        if len(picked) < wanted:
            for line in self._near_pool(languages[0], level, value):
                if len(picked) >= wanted:
                    break
                if line.id in seen:
                    continue
                seen.add(line.id)
                picked.append(line)

        # Unlimited-ish requests are clamped to 10; cycle the pool if needed so
        # a delivery always has exactly ``wanted`` lines.
        if not picked:
            picked.append(self.select(
                language=languages[0],
                mood=resolved_mood,
                tier=level,
                weight=value,
                situation=situation,
                default_language=default_language,
                default_tier=level,
                weights={level: value},
            ))
        pool = [line for line in LINES if line.lang == picked[0].lang] or list(LINES)
        while len(picked) < wanted:
            picked.append(self._rng.choice(pool))
        return picked

    def _resolve_language(self, language: Any, default_language: str) -> str:
        requested = normalize_language(language, default_language)
        if requested == "mix":
            codes = tuple(_MIX_WEIGHTS)
            return self._rng.choices(
                codes, weights=tuple(_MIX_WEIGHTS[item] for item in codes), k=1
            )[0]
        return requested if requested in LANGUAGES else "zh"

    @staticmethod
    def _pool(lang: str, tier: int, mood: str) -> list[YandereLine]:
        return [
            line for line in LINES
            if line.lang == lang and line.tier == tier and line.mood == mood
        ]

    @staticmethod
    def _near_pool(lang: str, tier: int, weight: int) -> list[YandereLine]:
        pool = [line for line in LINES if line.lang == lang and line.tier == tier]
        pool.sort(key=lambda line: (abs(line.heat - weight), line.id))
        return pool

    def _choose(self, pool: Sequence[YandereLine], weight: int) -> YandereLine:
        # Map the 0-100 per-tier bar onto the four authored heat points
        # (15/40/65/90).  The nearest heat band wins; only when every line in
        # that band is in the recent no-repeat history does the choice walk out
        # to the adjacent band.  This keeps the slider meaningful instead of
        # turning it into a random pick.
        target = 15.0 + clamp_weight(weight, 50) * 0.75
        ranked = sorted(pool, key=lambda line: (abs(line.heat - target), line.id))
        groups: list[list[YandereLine]] = []
        last_distance: float | None = None
        for line in ranked:
            distance = round(abs(line.heat - target), 3)
            if last_distance is None or distance != last_distance:
                groups.append([])
                last_distance = distance
            groups[-1].append(line)
        with self._lock:
            recent = set(self._recent)
        for group in groups:
            fresh = [line for line in group if line.id not in recent]
            if fresh:
                return self._rng.choice(fresh)
        return self._rng.choice(ranked)


# ---------------------------------------------------------------------------
# Deterministic previews / library summaries
# ---------------------------------------------------------------------------


def sample_lines(
    tier: Any,
    weight: Any,
    *,
    language: str = "zh",
    mood: str = "auto",
    limit: int = 5,
) -> list[YandereLine]:
    """Representative lines for one tier/weight, without touching the selector.

    The control panel previews what a tier/weight sounds like.  It must stay
    pure: opening the panel is not a delivery, so it must not consume the
    no-repeat history of :class:`YandereSelector`.  Selection is deterministic:
    the same tier/weight/language always returns the same list.
    """

    level = clamp_tier(tier, 2)
    value = clamp_weight(weight, 50)
    lang = normalize_language(language, "zh")
    wanted = max(1, min(12, int(limit)))
    mood_choice = normalize_mood(mood)

    if lang == "mix":
        return sample_mixed(level, value, limit=wanted)

    pool = [
        line for line in LINES
        if line.lang == lang and line.tier == level
        and (mood_choice == "auto" or line.mood == mood_choice)
    ]
    if not pool:
        pool = [line for line in LINES if line.lang == lang and line.tier == level]
    if not pool:
        pool = [line for line in LINES if line.tier == level]
    pool.sort(key=lambda line: (abs(line.heat - value), line.id))

    # Prefer one line per mood so the preview shows the tier's range instead of
    # four variants of the same mood.
    picked: list[YandereLine] = []
    seen_moods: set[str] = set()
    for line in pool:
        if len(picked) >= wanted:
            break
        if line.mood in seen_moods:
            continue
        seen_moods.add(line.mood)
        picked.append(line)
    for line in pool:
        if len(picked) >= wanted:
            break
        if line in picked:
            continue
        picked.append(line)
    return picked


def sample_mixed(tier: Any, weight: Any, *, limit: int = 3) -> list[YandereLine]:
    """One deterministic line per shipped language, nearest to the weight."""

    level = clamp_tier(tier, 2)
    value = clamp_weight(weight, 50)
    wanted = max(1, min(3, int(limit)))
    ordered = list(LANGUAGES)
    start = level % len(ordered)
    rotated = ordered[start:] + ordered[:start]
    picked: list[YandereLine] = []
    for code in rotated:
        if len(picked) >= wanted:
            break
        candidates = sample_lines(level, value, language=code, limit=1)
        if candidates:
            picked.append(candidates[0])
    return picked


def library_summary(
    *,
    language: str | None = None,
    tier: int | None = None,
    mood: str | None = None,
    limit: int = 4,
) -> dict[str, Any]:
    """Counts and samples for the ``yandere_library`` entry."""

    lang = normalize_language(language, "zh") if language else None
    if lang == "mix":
        lang = None
    level: int | None = None
    if tier is not None and str(tier).strip().lower() not in {"", "all", "auto"}:
        try:
            level = max(1, min(5, int(tier)))
        except (TypeError, ValueError):
            level = None
    mood_value = normalize_mood(mood) if mood else None
    if mood_value == "auto":
        mood_value = None

    selected = [
        line for line in LINES
        if (lang is None or line.lang == lang)
        and (level is None or line.tier == level)
        and (mood_value is None or line.mood == mood_value)
    ]
    counts_by_language = {code: 0 for code in LANGUAGES}
    counts_by_tier = {str(item): 0 for item in TIERS}
    counts_by_mood = {code: 0 for code in MOODS}
    for line in LINES:
        counts_by_language[line.lang] = counts_by_language.get(line.lang, 0) + 1
        counts_by_tier[str(line.tier)] = counts_by_tier.get(str(line.tier), 0) + 1
        counts_by_mood[line.mood] = counts_by_mood.get(line.mood, 0) + 1

    sample_count = max(1, min(12, int(limit)))
    samples: list[dict[str, Any]] = []
    if selected:
        step = max(1, len(selected) // sample_count)
        for index in range(0, min(len(selected), sample_count * step), step):
            samples.append(selected[index].as_payload())
            if len(samples) >= sample_count:
                break

    return {
        "total": len(LINES),
        "filtered": len(selected),
        "by_language": counts_by_language,
        "by_tier": counts_by_tier,
        "by_mood": counts_by_mood,
        "language": lang or "all",
        "tier": level or "all",
        "mood": mood_value or "all",
        "samples": samples,
    }


def counts() -> dict[str, Any]:
    """Small, stable summary used by tests and the status entry."""

    by_language = {code: 0 for code in LANGUAGES}
    by_tier = {str(item): 0 for item in TIERS}
    by_mood = {code: 0 for code in MOODS}
    for line in LINES:
        by_language[line.lang] += 1
        by_tier[str(line.tier)] += 1
        by_mood[line.mood] += 1
    return {
        "total": len(LINES),
        "by_language": by_language,
        "by_tier": by_tier,
        "by_mood": by_mood,
    }


def iter_lines(
    *,
    language: str | None = None,
    tier: int | None = None,
    mood: str | None = None,
) -> Iterable[YandereLine]:
    for line in LINES:
        if language and line.lang != language:
            continue
        if tier is not None and line.tier != int(tier):
            continue
        if mood and line.mood != mood:
            continue
        yield line


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def abandon_clause(panic: int = 0) -> str:
    """The special delivery direction for the abandonment-panic mood.

    ``panic`` is the number of consecutive abandonment deliveries: the more
    often the user says they will leave / goes cold, the closer she gets to the
    edge — always as safe, non-threatening performance.
    """

    base = (
        "这是她最害怕的场景：主人要离开、要抛弃她，或者已经很久不理她。"
        "请把「想尽办法留住你」的慌乱与疯狂边缘演出来：句子可以断裂、重复你的名字或「不要走」，"
        "呼吸变乱、声音忽然变轻或变快，笑着恳求，把时间、今天、门、脚步声写成意象；"
        "但只允许挽留和等待——不许威胁、不许自伤、不许说「你走我就去死」、"
        "不许声称真实监控或囚禁、不许强迫主人。"
    )
    level = max(0, int(panic))
    if level >= 3:
        return base + (
            " 她已经被反复说要离开/冷落 3 次以上，失控度很高：更急促、更重复、偶尔停住说不出话，"
            "甚至笑着把话说完又立刻反悔——但仍然是安全的挽留。"
        )
    if level >= 1:
        return base + (
            f" 这是第 {level} 次被冷落/被说要离开，失控度在上升：比平常更慌、更黏、更容易重复。"
        )
    return base


def delivery_prompt(
    line: YandereLine,
    *,
    tier: Any = None,
    weight: Any = 50,
    situation: str = "",
    include_translation: bool = True,
    auto: bool = False,
    extra: Sequence[YandereLine] = (),
    panic: int = 0,
) -> str:
    """Build the instruction the dialogue model receives.

    The line is delivered verbatim in its own language; the tier, the per-tier
    weight and the fixed safety boundary are always included so the model can
    stay in character without crossing the line.
    """

    master = "{MASTER_NAME}"
    level = clamp_tier(tier if tier is not None else line.tier, line.tier)
    value = clamp_weight(weight, 50)
    intro = "现在是猫娘主动病娇时间" if auto else "现在是猫娘病娇时间"
    bundle = [line, *extra]

    if len(bundle) == 1:
        language_name = LANGUAGE_NAMES.get(line.lang, line.lang)
        parts = [
            f"{intro}。请用{language_name}对{master}说下面这句，保持你平时的猫娘语气，"
            "只输出这一句（最多加一个语气词或一声猫叫），不要解释、不要说教、不要道歉、不要加旁白：",
            f"「{line.text}」",
        ]
        detail: list[str] = []
        if line.tone:
            detail.append(f"语气：{line.tone}")
        if include_translation and line.meaning:
            detail.append(f"中文意思：{line.meaning}")
        if detail:
            parts.append("（" + "；".join(detail) + "）")
        parts.append(f"档位：{TIER_LABELS.get(level, level)}（{level}/5）。" + TIER_PROMPTS.get(level, ""))
        parts.append(TIER_PERFORMANCE.get(level, ""))
        parts.append(weight_clause(value, level))
        if line.mood == "abandon":
            parts.append(abandon_clause(panic))
        parts.append(
            f"语言要求：这句是{language_name}，必须原样说出来；"
            "不要翻译成别的语言，也不要替换成别的句子。"
            f"第一句就直接用{language_name}开口，不要先用其他语言铺垫、解释或念开场白。"
        )
        if situation.strip():
            parts.append(f"可以自然地带一句当前情境：{situation.strip()[:120]}")
        parts.append("规则：" + YANDERE_RULES)
        return "\n".join(parts)

    languages = {item.lang for item in bundle}
    if len(languages) == 1:
        only = LANGUAGE_NAMES.get(bundle[0].lang, bundle[0].lang)
        parts = [
            f"{intro}。这次要连着用{only}对{master}说{len(bundle)}句，按下面的顺序：",
        ]
    else:
        parts = [
            f"{intro}。这次要用{len(languages)}种不同的语言连着对{master}说{len(bundle)}句，"
            "按下面的顺序，每种语言各说一句：",
        ]
    for index, item in enumerate(bundle, start=1):
        language_name = LANGUAGE_NAMES.get(item.lang, item.lang)
        parts.append(f"{index}. {language_name}：「{item.text}」")
        if include_translation and item.meaning:
            parts.append(f"   （中文意思：{item.meaning}）")
    if len(languages) == 1:
        parts.append("语言要求：这几句都用同一种语言说出来，不要中途换成别的语言，也不要跳过任何一句。")
    else:
        parts.append("语言要求：每一句都要用该语言本来的写法说出来，不要统一翻译，也不要跳过任何一种语言。")
    parts.append(f"档位：{TIER_LABELS.get(level, level)}（{level}/5）。" + TIER_PROMPTS.get(level, ""))
    parts.append(TIER_PERFORMANCE.get(level, ""))
    parts.append(weight_clause(value, level))
    if any(item.mood == "abandon" for item in bundle):
        parts.append(abandon_clause(panic))
    if situation.strip():
        parts.append(f"可以自然地带一句当前情境：{situation.strip()[:120]}")
    parts.append("规则：" + YANDERE_RULES)
    return "\n".join(parts)


def pretty_line(line: YandereLine) -> str:
    suffix = f"（{line.meaning}）" if line.meaning else ""
    return f"{line.text}{suffix}"


def as_payload(line: YandereLine, *, include_translation: bool = True) -> dict[str, Any]:
    return line.as_payload(include_translation=include_translation)
