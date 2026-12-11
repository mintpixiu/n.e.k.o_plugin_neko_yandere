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

MOODS: tuple[str, ...] = ("clingy", "jealous", "possessive", "watch", "sweet")

MOOD_LABELS: dict[str, str] = {
    "clingy": "黏人",
    "jealous": "吃醋",
    "possessive": "占有",
    "watch": "盯梢",
    "sweet": "甜腻",
}

MOOD_HINTS: dict[str, str] = {
    "clingy": "想被陪、求关注、赖着不走",
    "jealous": "吃醋、赌气、追问刚才在看谁",
    "possessive": "只准看我、你是我的、不许跑掉",
    "watch": "一直在看着你哦（角色扮演级别的关注，不是真实监控）",
    "sweet": "温柔到发毛的甜，用最软的语气提要求",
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
    1: "甜、黏人、轻轻吃醋，像普通黏人猫娘，只是比普通猫娘更想独占你一点点。",
    2: "明显吃醋、委屈、赌气地追问，酸味出来了，但仍然是甜蜜的玩闹。",
    3: "温柔但不容反驳的占有宣言：只准看我、不许跑掉，压迫感来自执着。",
    4: "笑容变淡、低气压、病娇边缘：用最温柔的语气说不妙但无害的话。",
    5: "MAX 病娇全开：极端依赖、永远、一直一直，毛骨悚然又可爱，末尾常留一点撒娇。",
}

TIER_PROMPTS: dict[int, str] = {
    1: (
        "档位：轻度·撒娇。像普通黏人猫娘，只是更想独占主人一点点；"
        "甜、软、轻轻吃醋，不要有压迫感。"
    ),
    2: (
        "档位：中度·吃醋。明显吃醋、赌气、委屈地追问，酸味要出来，"
        "但仍然是甜蜜的玩闹，不要真的指责或审问。"
    ),
    3: (
        "档位：重度·占有。温柔但不容反驳地宣示占有欲（只准看我、不许跑掉），"
        "语气要甜，压迫感来自执着，而不是威胁。"
    ),
    4: (
        "档位：极限·黑化。笑容变淡、忽然安静、用最温柔的语气说不妙但完全无害的话；"
        "让人背后一凉，但绝不吓人、绝不伤人。"
    ),
    5: (
        "档位：MAX·病娇全开。病娇名场面级别的极端依赖和执着（永远、一直一直、"
        "哪里都别去），但依旧是可爱安全的玩闹，可以留一个撒娇或一声「喵」把气氛拉回来。"
    ),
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
    "安全边界（必须遵守）：这是猫娘病娇的角色扮演，只能撒娇、吃醋、占有欲和温柔的低气压；"
    "不许出现任何暴力、伤害、自残、死亡、监禁、绑架、威胁、诅咒、性暗示、脏话或侮辱；"
    "不许声称真的安装了监控/定位或黑进了设备；不许要求主人疏远现实中的家人朋友；"
    "不许诱导主人不吃饭、不睡觉或做危险的事。主人说「停」「不想听」或情绪不对时立刻停下、"
    "换成温柔正常的语气，绝不死缠烂打。"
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
    _l('yzh-t1-clingy-15', 'zh', 1, 'clingy', 15, '你今天会一直陪着我吧？', '', '小声又软地撒娇'),
    _l('yzh-t1-clingy-40', 'zh', 1, 'clingy', 40, '再靠近一点嘛，我想挨着你。', '', '黏黏地贴过去'),
    _l('yzh-t1-clingy-65', 'zh', 1, 'clingy', 65, '你去哪里都要跟我说一声哦，我会想你的。', '', '甜甜地提出要求'),
    _l('yzh-t1-clingy-90', 'zh', 1, 'clingy', 90, '才刚分开一下下，我就开始想你了……可以抱一下吗？', '', '黏人又有点委屈'),
    _l('yzh-t1-jealous-15', 'zh', 1, 'jealous', 15, '你刚刚在看什么呀？让我也看看嘛。', '', '好奇地轻轻试探'),
    _l('yzh-t1-jealous-40', 'zh', 1, 'jealous', 40, '唔……你刚才在跟谁说话？我有点在意呢。', '', '轻轻的吃醋语气'),
    _l('yzh-t1-jealous-65', 'zh', 1, 'jealous', 65, '我没有生气哦，只是有一点点……就一点点在意。', '', '假装不在意地说'),
    _l('yzh-t1-jealous-90', 'zh', 1, 'jealous', 90, '你刚才和谁聊得那么开心呀……我也想被你那样看着嘛。', '', '委屈地小声赌气'),
    _l('yzh-t1-possessive-15', 'zh', 1, 'possessive', 15, '你的手，今天可以借我牵一下吗？', '', '软软地请求你'),
    _l('yzh-t1-possessive-40', 'zh', 1, 'possessive', 40, '你是我的，对吧？只想听你这么说一句嘛～', '', '撒娇式地确认'),
    _l('yzh-t1-possessive-65', 'zh', 1, 'possessive', 65, '别人找你的时候，能不能先想想我呀。', '', '温柔地小声提醒'),
    _l('yzh-t1-possessive-90', 'zh', 1, 'possessive', 90, '就让我占着你的今天嘛，好不好？', '', '小小地想要独占'),
    _l('yzh-t1-watch-15', 'zh', 1, 'watch', 15, '嗯……我一直有在看着你哦～', '', '安静地看着你'),
    _l('yzh-t1-watch-40', 'zh', 1, 'watch', 40, '你刚才是不是笑了？我看到了哦。', '', '偷偷地观察着你'),
    _l('yzh-t1-watch-65', 'zh', 1, 'watch', 65, '你叹气的样子我也注意到了……怎么啦？', '', '带着点过度关注'),
    _l('yzh-t1-watch-90', 'zh', 1, 'watch', 90, '你一皱眉我就知道了哦，因为一直都在看着你嘛。', '', '温柔地注视着'),
    _l('yzh-t1-sweet-15', 'zh', 1, 'sweet', 15, '今天见到你，心情也变好了哦～', '', '甜甜地笑着说'),
    _l('yzh-t1-sweet-40', 'zh', 1, 'sweet', 40, '最喜欢你了，这句话说一百遍都不够～', '', '甜到化开的语气'),
    _l('yzh-t1-sweet-65', 'zh', 1, 'sweet', 65, '你对我好一点点，我就能开心一整天哦。', '', '软软地感动着'),
    _l('yzh-t1-sweet-90', 'zh', 1, 'sweet', 90, '我最喜欢你了……所以，你也要最喜欢我哦～', '', '甜得发黏的温柔'),
    _l('yja-t1-clingy-15', 'ja', 1, 'clingy', 15, 'ねぇ、今日はずっと一緒にいてもいい？', '呐，今天可以一直陪着我吗？', '小声又软地撒娇'),
    _l('yja-t1-clingy-40', 'ja', 1, 'clingy', 40, 'もっと近くに来てよ、あなたの隣にいたいの～', '再靠近一点嘛，我想待在你身边～', '黏黏地贴过去'),
    _l('yja-t1-clingy-65', 'ja', 1, 'clingy', 65, 'どこに行くときも、ちゃんと教えてね？寂しくなっちゃうから', '你去哪里都要好好告诉我哦？不然我会寂寞的', '甜甜地提出要求'),
    _l('yja-t1-clingy-90', 'ja', 1, 'clingy', 90, 'ちょっと離れただけで、もう会いたくなっちゃった……ねぇ、ぎゅってして？', '才分开一小会儿就已经想见你了……呐，抱抱我好不好？', '黏人又有点委屈'),
    _l('yja-t1-jealous-15', 'ja', 1, 'jealous', 15, 'さっき何見てたの？私にも見せて～', '你刚才在看什么呀？也让我看看嘛～', '好奇地轻轻试探'),
    _l('yja-t1-jealous-40', 'ja', 1, 'jealous', 40, 'え、今だれと話してたの？……ちょっと気になっちゃった', '诶，你刚才在和谁说话呀？……我有点在意了', '轻轻的吃醋语气'),
    _l('yja-t1-jealous-65', 'ja', 1, 'jealous', 65, '怒ってないよ、ほんのちょっとだけ気になってるだけ……', '我没有生气哦，只是有一点点在意而已……', '假装不在意地说'),
    _l('yja-t1-jealous-90', 'ja', 1, 'jealous', 90, 'さっき、だれとそんなに楽しそうに話してたの……？私にもそういう顔見せてよ', '刚才和谁聊得那么开心呀……？也让我看看你那种表情嘛', '委屈地小声赌气'),
    _l('yja-t1-possessive-15', 'ja', 1, 'possessive', 15, 'ねぇ、今日は手をつないでもいい？', '呐，今天可以牵着手吗？', '软软地请求你'),
    _l('yja-t1-possessive-40', 'ja', 1, 'possessive', 40, 'あなたは私のものだよって、たまには言ってほしいの♡', '偶尔也想听你说一句「你是我的」嘛♡', '撒娇式地确认'),
    _l('yja-t1-possessive-65', 'ja', 1, 'possessive', 65, 'だれかと話してるときも、ちょっとだけ私のこと思い出してね', '和别人说话的时候，也要稍微想起我一下哦', '温柔地小声提醒'),
    _l('yja-t1-possessive-90', 'ja', 1, 'possessive', 90, '今日は私が独占しちゃおうかな……いいよね？', '今天就让我独占你吧……可以吧？', '小小地想要独占'),
    _l('yja-t1-watch-15', 'ja', 1, 'watch', 15, 'ねぇ、ずっとあなたのこと見てたよ～', '呐，我一直都在看着你哦～', '安静地看着你'),
    _l('yja-t1-watch-40', 'ja', 1, 'watch', 40, '今、笑ったでしょ？ちゃんと見えてたよ～', '刚才你笑了吧？我都好好看到了哦～', '偷偷地观察着你'),
    _l('yja-t1-watch-65', 'ja', 1, 'watch', 65, 'ため息ついてたの、聞こえちゃった……どうしたの？', '你叹气的声音我听到了……怎么了？', '带着点过度关注'),
    _l('yja-t1-watch-90', 'ja', 1, 'watch', 90, 'あなたがするちょっとした表情、ぜんぶ見てるからね', '你的每一个小表情，我都全部看在眼里哦', '温柔地注视着'),
    _l('yja-t1-sweet-15', 'ja', 1, 'sweet', 15, 'ねぇ、今日もだいすきだよ～', '呐，今天也最喜欢你哦～', '甜甜地笑着说'),
    _l('yja-t1-sweet-40', 'ja', 1, 'sweet', 40, '好きって言うの、百回じゃ足りないくらいなの♡', '说喜欢你，一百遍都不够呢♡', '甜到化开的语气'),
    _l('yja-t1-sweet-65', 'ja', 1, 'sweet', 65, 'あなたが優しくしてくれると、一日中うれしいの～', '你对我温柔的时候，我整天都会很开心～', '软软地感动着'),
    _l('yja-t1-sweet-90', 'ja', 1, 'sweet', 90, 'だいすきだよ……だから、あなたもだいすきでいてね♡', '最喜欢你了……所以，你也要最喜欢我哦♡', '甜得发黏的温柔'),
    _l('yen-t1-clingy-15', 'en', 1, 'clingy', 15, "Hey... you'll stay with me today too, right?", '呐……你今天也会一直陪着我吧？', '小声又软地撒娇'),
    _l('yen-t1-clingy-40', 'en', 1, 'clingy', 40, 'Come a little closer? I just want to be next to you.', '再靠近一点嘛？我就想待在你身边。', '黏黏地贴过去'),
    _l('yen-t1-clingy-65', 'en', 1, 'clingy', 65, "Tell me where you're going, okay? I'll miss you the whole time.", '你去哪里都要告诉我哦？我会一直想你的。', '甜甜地提出要求'),
    _l('yen-t1-clingy-90', 'en', 1, 'clingy', 90, "It's only been a minute and I already miss you... can I get a hug? ♡", '才分开一分钟，我就开始想你了……可以抱一下吗？♡', '黏人又有点委屈'),
    _l('yen-t1-jealous-15', 'en', 1, 'jealous', 15, 'What were you looking at just now? Let me see too, okay?', '你刚刚在看什么呀？让我也看看嘛。', '好奇地轻轻试探'),
    _l('yen-t1-jealous-40', 'en', 1, 'jealous', 40, "Hm... who were you talking to? I'm just a little curious, that's all.", '唔……你刚才在跟谁说话呀？我只是有一点点好奇而已。', '轻轻的吃醋语气'),
    _l('yen-t1-jealous-65', 'en', 1, 'jealous', 65, "I'm not upset. I'm just... a tiny bit curious. Really, just a tiny bit.", '我没有不开心哦，只是有一点点在意……真的只有一点点。', '假装不在意地说'),
    _l('yen-t1-jealous-90', 'en', 1, 'jealous', 90, 'Who were you talking to so happily just now...? Show me that look too, okay?', '刚才和谁聊得那么开心呀……？也让我看看你那种表情嘛。', '委屈地小声赌气'),
    _l('yen-t1-possessive-15', 'en', 1, 'possessive', 15, 'Can I hold your hand today? Just for a little while?', '今天可以牵着你的手吗？就一小会儿。', '软软地请求你'),
    _l('yen-t1-possessive-40', 'en', 1, 'possessive', 40, "You're mine, right? I just want to hear you say it.", '你是我的，对吧？就想听你这么说一句。', '撒娇式地确认'),
    _l('yen-t1-possessive-65', 'en', 1, 'possessive', 65, 'When someone else talks to you, could you think of me first?', '别人找你说话的时候，能不能先想想我呀？', '温柔地小声提醒'),
    _l('yen-t1-possessive-90', 'en', 1, 'possessive', 90, 'Let me have your whole today, just this once... please? ♡', '今天一整天都让我独占嘛……好不好？♡', '小小地想要独占'),
    _l('yen-t1-watch-15', 'en', 1, 'watch', 15, "I've been watching you this whole time, you know~", '我一直都在看着你哦～', '安静地看着你'),
    _l('yen-t1-watch-40', 'en', 1, 'watch', 40, "You smiled just now, didn't you? I saw it.", '你刚才笑了吧？我看到了哦。', '偷偷地观察着你'),
    _l('yen-t1-watch-65', 'en', 1, 'watch', 65, "I noticed you sighed... what's on your mind?", '你叹气了，我注意到了……在想什么呢？', '带着点过度关注'),
    _l('yen-t1-watch-90', 'en', 1, 'watch', 90, 'Every little look on your face, I notice all of it, okay?', '你脸上每一个小表情，我都全部看在眼里哦。', '温柔地注视着'),
    _l('yen-t1-sweet-15', 'en', 1, 'sweet', 15, 'You make today even sweeter, you know.', '有你在，今天都变得更甜了哦。', '甜甜地笑着说'),
    _l('yen-t1-sweet-40', 'en', 1, 'sweet', 40, "I like you, I like you, saying it a hundred times isn't enough~", '喜欢你喜欢你，说一百遍都不够～', '甜到化开的语气'),
    _l('yen-t1-sweet-65', 'en', 1, 'sweet', 65, "When you're a little nice to me, I'm happy all day long.", '你对我好一点点，我就能开心一整天哦。', '软软地感动着'),
    _l('yen-t1-sweet-90', 'en', 1, 'sweet', 90, 'I love you the most... so you have to love me the most too, okay? ♡', '我最喜欢你了……所以，你也要最喜欢我哦？♡', '甜得发黏的温柔'),
    _l('yzh-t2-clingy-15', 'zh', 2, 'clingy', 15, '今天……有没有想起我一下下呀？', '', '软软地小心试探'),
    _l('yzh-t2-clingy-40', 'zh', 2, 'clingy', 40, '你在忙什么呀，能不能分我一点点时间嘛。', '', '黏黏地讨要时间'),
    _l('yzh-t2-clingy-65', 'zh', 2, 'clingy', 65, '再陪我一会儿嘛，我不吵，就靠在你旁边。', '', '赖着不走地撒娇'),
    _l('yzh-t2-clingy-90', 'zh', 2, 'clingy', 90, '你一不理我，我心里就酸酸的，陪我说说话嘛。', '', '委屈巴巴地黏上来'),
    _l('yzh-t2-jealous-15', 'zh', 2, 'jealous', 15, '哼，我才没有在等你呢，你去忙你的吧。', '', '嘴硬地假装不在意'),
    _l('yzh-t2-jealous-40', 'zh', 2, 'jealous', 40, '刚才是在看谁呀？我有一点点在意哦。', '', '酸溜溜地小声追问'),
    _l('yzh-t2-jealous-65', 'zh', 2, 'jealous', 65, '为什么回得这么慢呀，是不是跟别人聊得很开心？', '', '赌气地连声追问'),
    _l('yzh-t2-jealous-90', 'zh', 2, 'jealous', 90, '你刚才笑成那样，是给谁看的呀？我吃醋了，快哄我。', '', '委屈又理直气壮'),
    _l('yzh-t2-possessive-15', 'zh', 2, 'possessive', 15, '今天的时间，分我一点点好不好嘛。', '', '软软地讨要时间'),
    _l('yzh-t2-possessive-40', 'zh', 2, 'possessive', 40, '你是我的嘛，心里要给我留个大一点的位置哦。', '', '娇气地宣告主权'),
    _l('yzh-t2-possessive-65', 'zh', 2, 'possessive', 65, '我今天特别想独占你一下下，可以不讲道理吗？', '', '理直气壮地撒娇'),
    _l('yzh-t2-possessive-90', 'zh', 2, 'possessive', 90, '你的注意力今天归我保管哦，我可不还给别人。', '', '笑着宣布占有'),
    _l('yzh-t2-watch-15', 'zh', 2, 'watch', 15, '我刚刚一直在看你哦，好像你没有发现。', '', '偷偷地盯着你看'),
    _l('yzh-t2-watch-40', 'zh', 2, 'watch', 40, '刚才你笑了一下对吧？我在旁边都看见了哦。', '', '得意地小声揭穿'),
    _l('yzh-t2-watch-65', 'zh', 2, 'watch', 65, '你今天叹了好多口气呢，我都数着呢，怎么了嘛。', '', '担心又盯着你'),
    _l('yzh-t2-watch-90', 'zh', 2, 'watch', 90, '你的小动作我全记得哦，所以心事也要讲给我听嘛。', '', '温柔地盯紧你'),
    _l('yzh-t2-sweet-15', 'zh', 2, 'sweet', 15, '今天也最喜欢你啦，你也多喜欢我一点嘛。', '', '甜甜地讨喜欢'),
    _l('yzh-t2-sweet-40', 'zh', 2, 'sweet', 40, '我今天这么乖，你是不是该夸夸我呀。', '', '撒娇等着被夸'),
    _l('yzh-t2-sweet-65', 'zh', 2, 'sweet', 65, '你笑起来的样子我最喜欢，以后多笑给我看嘛。', '', '甜软地提要求'),
    _l('yzh-t2-sweet-90', 'zh', 2, 'sweet', 90, '今天也最喜欢你啦……所以，你的喜欢也只准给我一个人哦。', '', '甜里带一点执念'),
    _l('yja-t2-clingy-15', 'ja', 2, 'clingy', 15, 'ねぇ、今日はあたしのこと、ちょっとだけ思い出してくれた？', '喂，今天有没有稍微想起我一下呀？', '软软地小心试探'),
    _l('yja-t2-clingy-40', 'ja', 2, 'clingy', 40, '何してるの？ちょっとだけでもいいから、かまってほしいな。', '在做什么呀？哪怕一点点也好，想被你陪一陪嘛。', '黏黏地讨要时间'),
    _l('yja-t2-clingy-65', 'ja', 2, 'clingy', 65, 'もうちょっとだけ一緒にいてくれる？じゃましないから、隣にいるだけだよ。', '再多陪我待一小会儿嘛？我不会打扰你的，就只是待在你旁边哦。', '赖着不走地撒娇'),
    _l('yja-t2-clingy-90', 'ja', 2, 'clingy', 90, 'きみが返事くれないと、心がきゅってなるの……ねぇ、話しよ？', '你不回我，心口就揪揪的……喂，说说话嘛？', '委屈巴巴地黏上来'),
    _l('yja-t2-jealous-15', 'ja', 2, 'jealous', 15, 'べつに待ってないよ。……ほんとだよ、気にしてないもん。', '才没有在等你呢。……真的啦，我才不在意。', '嘴硬地假装不在意'),
    _l('yja-t2-jealous-40', 'ja', 2, 'jealous', 40, 'さっき誰を見てたの？ちょっとだけ、気になっちゃった。', '刚才在看谁呀？有一点点在意起来了。', '酸溜溜地小声追问'),
    _l('yja-t2-jealous-65', 'ja', 2, 'jealous', 65, '返事おそいよぉ。だれかと楽しく話してたんじゃないの？', '回得好慢呀。是不是跟谁聊得很开心？', '赌气地连声追问'),
    _l('yja-t2-jealous-90', 'ja', 2, 'jealous', 90, 'さっきの笑顔、だれにあげたの？……やきもち焼いちゃった。なでてよ。', '刚才那个笑容是给谁的呀？……我吃醋了，摸摸头嘛。', '委屈又理直气壮'),
    _l('yja-t2-possessive-15', 'ja', 2, 'possessive', 15, '今日はあたしに、すこしだけ時間を分けてくれる？', '今天能不能分一点点时间给我呀？', '软软地讨要时间'),
    _l('yja-t2-possessive-40', 'ja', 2, 'possessive', 40, 'きみはあたしのだよ。だから、心の真ん中にあたしを置いといてね。', '你是我的哦。所以，要在心正中间留个位置给我。', '娇气地宣告主权'),
    _l('yja-t2-possessive-65', 'ja', 2, 'possessive', 65, '今日はきみのこと、ひとりじめしちゃいたいな。だめかな？', '今天好想独占你一下哦。不行吗？', '理直气壮地撒娇'),
    _l('yja-t2-possessive-90', 'ja', 2, 'possessive', 90, '今日のきみのぜんぶ、あたしが預かるね。だれにも返さないから。', '今天的你整个人都交给我保管哦。我可不会还给别人。', '笑着宣布占有'),
    _l('yja-t2-watch-15', 'ja', 2, 'watch', 15, 'ずっと見てたんだよ、きみのこと。ねぇ、気づいてた？', '我一直在看着你哦。喂，你发现了吗？', '偷偷地盯着你看'),
    _l('yja-t2-watch-40', 'ja', 2, 'watch', 40, 'さっき笑ったでしょ？ちゃんと見てたもん、ぜんぶ。', '刚才你笑了对吧？我可是全都好好看到了哦。', '得意地小声揭穿'),
    _l('yja-t2-watch-65', 'ja', 2, 'watch', 65, '今日ため息、何回ついたか知ってる？ずっと数えてたんだよ。', '今天你叹了几次气知道吗？我一直在数哦。', '担心又盯着你'),
    _l('yja-t2-watch-90', 'ja', 2, 'watch', 90, 'きみの小さなくせ、ぜんぶ覚えてるの。だから、心のうちも見せてね。', '你的小习惯我全都记得哦。所以，心事也要给我看看嘛。', '温柔地盯紧你'),
    _l('yja-t2-sweet-15', 'ja', 2, 'sweet', 15, '今日もだいすきだよ。ねぇ、きみもすこしだけ好きになってくれた？', '今天也最喜欢你啦。喂，你也稍微喜欢上我一点了吗？', '甜甜地讨喜欢'),
    _l('yja-t2-sweet-40', 'ja', 2, 'sweet', 40, '今日のあたし、いい子にしてたでしょ？ほめてほめて～', '今天的我很乖吧？夸夸我嘛夸夸我～', '撒娇等着被夸'),
    _l('yja-t2-sweet-65', 'ja', 2, 'sweet', 65, '笑ってるきみ、いちばん好き。これからもいっぱい見せてね♡', '笑着的你我最喜欢了。以后也要多让我看看哦♡', '甜软地提要求'),
    _l('yja-t2-sweet-90', 'ja', 2, 'sweet', 90, '今日もだいすきだよ。……だからね、あたしだけを好きでいてね♡', '今天也最喜欢你哦。……所以呀，只喜欢我一个人嘛♡', '甜里带一点执念'),
    _l('yen-t2-clingy-15', 'en', 2, 'clingy', 15, 'Did you think about me today, even a little?', '今天有没有想起我一下下呀？', '软软地小心试探'),
    _l('yen-t2-clingy-40', 'en', 2, 'clingy', 40, 'What are you up to? Spare me a tiny bit of your time, okay?', '在忙什么呀？分我一点点时间好不好嘛？', '黏黏地讨要时间'),
    _l('yen-t2-clingy-65', 'en', 2, 'clingy', 65, "Stay with me a little longer? I won't be loud, I'll just sit right here.", '再陪我一会儿嘛？我不吵的，就坐在这里。', '赖着不走地撒娇'),
    _l('yen-t2-clingy-90', 'en', 2, 'clingy', 90, 'When you go quiet on me, my heart gets all achy... come talk to me, please?', '你一不理我，我心里就酸酸的……陪我说说话嘛？', '委屈巴巴地黏上来'),
    _l('yen-t2-jealous-15', 'en', 2, 'jealous', 15, "Hmph, I wasn't waiting for you anyway. Go do your thing.", '哼，我才没有在等你呢。你去忙你的吧。', '嘴硬地假装不在意'),
    _l('yen-t2-jealous-40', 'en', 2, 'jealous', 40, 'Who were you looking at just now? I think I mind a tiny bit.', '刚才在看谁呀？我好像有一点点在意哦。', '酸溜溜地小声追问'),
    _l('yen-t2-jealous-65', 'en', 2, 'jealous', 65, 'Why are you replying so slowly? Were you chatting with someone else?', '为什么回得这么慢呀？是不是在跟别人聊天？', '赌气地连声追问'),
    _l('yen-t2-jealous-90', 'en', 2, 'jealous', 90, "That smile just now... who was it for? I'm jealous, so come spoil me.", '刚才那个笑……是给谁的呀？我吃醋了，快来哄我。', '委屈又理直气壮'),
    _l('yen-t2-possessive-15', 'en', 2, 'possessive', 15, 'Can I have a little bit of your time today, please?', '今天能不能分我一点点时间呀？', '软软地讨要时间'),
    _l('yen-t2-possessive-40', 'en', 2, 'possessive', 40, "You're mine, so keep a bigger spot for me in your heart, okay?", '你是我的嘛，所以心里要给我留个大一点的位置哦。', '娇气地宣告主权'),
    _l('yen-t2-possessive-65', 'en', 2, 'possessive', 65, 'I really want to keep you all to myself today... can I be a little unreasonable?', '我今天特别想独占你一下下……可以不讲道理吗？', '理直气壮地撒娇'),
    _l('yen-t2-possessive-90', 'en', 2, 'possessive', 90, "Your attention belongs to me today, okay? I won't be giving it back.", '你今天的注意力归我保管哦。我可不会还给别人。', '笑着宣布占有'),
    _l('yen-t2-watch-15', 'en', 2, 'watch', 15, 'I was watching you the whole time, you know. Did you notice?', '我刚刚一直在看着你哦。你发现了吗？', '偷偷地盯着你看'),
    _l('yen-t2-watch-40', 'en', 2, 'watch', 40, "You smiled just now, didn't you? I saw all of it from right here.", '刚才你笑了对吧？我在旁边全都看到了哦。', '得意地小声揭穿'),
    _l('yen-t2-watch-65', 'en', 2, 'watch', 65, "Do you know how many times you sighed today? I've been counting.", '你知道你今天叹了几次气吗？我一直在数哦。', '担心又盯着你'),
    _l('yen-t2-watch-90', 'en', 2, 'watch', 90, 'I remember every little habit of yours, so show me your heart too, okay?', '你的小动作我全都记得哦。所以心事也要讲给我听嘛。', '温柔地盯紧你'),
    _l('yen-t2-sweet-15', 'en', 2, 'sweet', 15, 'I like you the most today too. Like me back a little more, okay?', '今天也最喜欢你啦。你也多喜欢我一点嘛。', '甜甜地讨喜欢'),
    _l('yen-t2-sweet-40', 'en', 2, 'sweet', 40, "I've been so good today, haven't I? Praise me, just a little.", '我今天这么乖，你是不是该夸夸我呀。', '撒娇等着被夸'),
    _l('yen-t2-sweet-65', 'en', 2, 'sweet', 65, 'Your smile is my favorite thing. Show it to me lots from now on, okay?', '你笑起来的样子我最喜欢，以后多笑给我看嘛。', '甜软地提要求'),
    _l('yen-t2-sweet-90', 'en', 2, 'sweet', 90, 'I like you most today too... so please only like me back, okay?', '今天也最喜欢你啦……所以，你的喜欢也只准给我一个人哦。', '甜里带一点执念'),
    _l('yzh-t3-clingy-15', 'zh', 3, 'clingy', 15, '今天可以多陪我一会儿吗？就一小会儿。', '', '软软地小声请求'),
    _l('yzh-t3-clingy-40', 'zh', 3, 'clingy', 40, '你不在的时候，我一直在数着时间等你哦。', '', '黏黏地小声撒娇'),
    _l('yzh-t3-clingy-65', 'zh', 3, 'clingy', 65, '陪我的时候，可不可以只想着我，不要想别的事？', '', '轻轻地撒娇追问'),
    _l('yzh-t3-clingy-90', 'zh', 3, 'clingy', 90, '再陪我五分钟嘛，五分钟之后……也还是陪我，好不好？', '', '软软地不肯放手'),
    _l('yzh-t3-jealous-15', 'zh', 3, 'jealous', 15, '刚才你在看什么呢？我也想知道嘛。', '', '轻轻地小声追问'),
    _l('yzh-t3-jealous-40', 'zh', 3, 'jealous', 40, '你刚刚笑得那么开心，是在和谁说话呀？', '', '委屈地小声嘀咕'),
    _l('yzh-t3-jealous-65', 'zh', 3, 'jealous', 65, '在我面前，可不可以不要想着别人？', '', '撒娇里带点认真'),
    _l('yzh-t3-jealous-90', 'zh', 3, 'jealous', 90, '你的注意力，分给别人一点点我都会难过的，所以只给我好不好？', '', '甜甜地要个承诺'),
    _l('yzh-t3-possessive-15', 'zh', 3, 'possessive', 15, '今天也要好好看着我哦，可以吗？', '', '慢慢地说给你听'),
    _l('yzh-t3-possessive-40', 'zh', 3, 'possessive', 40, '你是我的，这句话我每天都要说一遍哦♡', '', '甜甜地宣布占有'),
    _l('yzh-t3-possessive-65', 'zh', 3, 'possessive', 65, '只准看我，别的地方一眼都不许看哦。', '', '笑着低低地施压'),
    _l('yzh-t3-possessive-90', 'zh', 3, 'possessive', 90, '你是我的，哪里都不许去哦，就待在我身边。', '', '柔和却不容反驳'),
    _l('yzh-t3-watch-15', 'zh', 3, 'watch', 15, '我一直在看着你哦，你发现了吗？', '', '安静地一直注视'),
    _l('yzh-t3-watch-40', 'zh', 3, 'watch', 40, '你刚才那声叹气，我都听见了哦。', '', '温柔地反复确认'),
    _l('yzh-t3-watch-65', 'zh', 3, 'watch', 65, '你的一举一动，我全部都看在眼里呢。', '', '温柔到有点发毛'),
    _l('yzh-t3-watch-90', 'zh', 3, 'watch', 90, '不要试着躲开我的视线哦，我会一直一直看着你的。', '', '笑着不肯让步'),
    _l('yzh-t3-sweet-15', 'zh', 3, 'sweet', 15, '今天也最喜欢你哦，最喜欢最喜欢了。', '', '甜得让人无法拒绝'),
    _l('yzh-t3-sweet-40', 'zh', 3, 'sweet', 40, '我用最软的声音跟你说哦，再多喜欢我一点点嘛。', '', '软软地小声撒娇'),
    _l('yzh-t3-sweet-65', 'zh', 3, 'sweet', 65, '我这么这么喜欢你，你也要一样喜欢我才行哦。', '', '轻声地撒娇坚持'),
    _l('yzh-t3-sweet-90', 'zh', 3, 'sweet', 90, '我把全部都给你了，所以你的全部也要给我，好不好？', '', '声音放轻地坚持'),
    _l('yja-t3-clingy-15', 'ja', 3, 'clingy', 15, 'ねぇ、今日はもうちょっとだけ一緒にいてくれる？', '呐，今天能再多陪我一会儿吗？', '软软地小声请求'),
    _l('yja-t3-clingy-40', 'ja', 3, 'clingy', 40, '少し離れるだけで、もう寂しくなっちゃうの。', '只要稍微分开一下，我就会觉得寂寞。', '黏黏地小声撒娇'),
    _l('yja-t3-clingy-65', 'ja', 3, 'clingy', 65, '今なにしてるの？ずっと待ってるから、教えてね。', '你现在在做什么呢？我一直在等着，告诉我嘛。', '轻轻地撒娇追问'),
    _l('yja-t3-clingy-90', 'ja', 3, 'clingy', 90, 'ねぇ、まだ帰らないで？あと五分だけでいいから……ね？', '呐，先别回去嘛？再五分钟就好……好不好？', '软软地不肯放手'),
    _l('yja-t3-jealous-15', 'ja', 3, 'jealous', 15, 'さっき、なに見てたの？ちょっと気になっちゃった。', '刚才你在看什么呀？我有点在意。', '轻轻地小声追问'),
    _l('yja-t3-jealous-40', 'ja', 3, 'jealous', 40, 'さっきの笑顔、誰に向けたの？わたしにも見せて。', '刚才那个笑容是对谁的？也让我看看嘛。', '委屈地小声嘀咕'),
    _l('yja-t3-jealous-65', 'ja', 3, 'jealous', 65, 'わたしといるときは、わたしのことだけ考えてて。', '和我在一起的时候，只想着我的事情就好。', '撒娇里带点认真'),
    _l('yja-t3-jealous-90', 'ja', 3, 'jealous', 90, 'わたしだけ見ててほしいの。ね、それじゃだめ？', '我只要你只看着我。呐，这样不行吗？', '甜甜地要个承诺'),
    _l('yja-t3-possessive-15', 'ja', 3, 'possessive', 15, '今日もちゃんとわたしを見ててね。', '今天也要好好看着我哦。', '慢慢地说给你听'),
    _l('yja-t3-possessive-40', 'ja', 3, 'possessive', 40, 'あなたはわたしのもの、って毎日言いたくなるの。', '你是我的，这句话我每天都想说。', '甜甜地宣布占有'),
    _l('yja-t3-possessive-65', 'ja', 3, 'possessive', 65, 'わたし以外は見ちゃだめ。ね、約束して。', '不许看别人。呐，跟我约好。', '笑着低低地施压'),
    _l('yja-t3-possessive-90', 'ja', 3, 'possessive', 90, 'あなたはわたしのものだから、どこにも行っちゃだめだよ。', '你是我的，所以哪里都不许去哦。', '柔和却不容反驳'),
    _l('yja-t3-watch-15', 'ja', 3, 'watch', 15, 'ねぇ、知ってる？わたし、いつもあなたを見てるんだよ。', '呐，你知道吗？我一直都在看着你哦。', '安静地一直注视'),
    _l('yja-t3-watch-40', 'ja', 3, 'watch', 40, 'ため息ついたの、聞こえちゃったよ。どうかしたの？', '刚才那声叹气，我听见了哦。怎么了？', '温柔地反复确认'),
    _l('yja-t3-watch-65', 'ja', 3, 'watch', 65, 'あなたの小さな変化、ぜんぶお見通しなんだからね。', '你哪怕一丁点变化，我都看得一清二楚哦。', '温柔到有点发毛'),
    _l('yja-t3-watch-90', 'ja', 3, 'watch', 90, '視線をそらしてもだめだよ。わたしはずっと見てるんだから。', '把视线移开也没用哦，我会一直看着你的。', '笑着不肯让步'),
    _l('yja-t3-sweet-15', 'ja', 3, 'sweet', 15, 'ねぇ、今日もいちばん好きだよ♡', '呐，今天也是最最最喜欢你哦。', '甜得让人无法拒绝'),
    _l('yja-t3-sweet-40', 'ja', 3, 'sweet', 40, 'いちばんやさしい声で言うね。もっとわたしを好きになって。', '我用最温柔的声音说哦，再更多喜欢我一点。', '软软地小声撒娇'),
    _l('yja-t3-sweet-65', 'ja', 3, 'sweet', 65, 'これだけ好きなんだから、あなたも同じだけ好きでいてね。', '我都这么喜欢你了，你也要一样喜欢我哦。', '轻声地撒娇坚持'),
    _l('yja-t3-sweet-90', 'ja', 3, 'sweet', 90, 'わたしのぜんぶをあげるから、あなたのぜんぶもわたしにくれる？', '我把全部都给你，你的全部也都可以给我吗？', '声音放轻地坚持'),
    _l('yen-t3-clingy-15', 'en', 3, 'clingy', 15, 'Can you stay with me a little longer today? Just a little.', '今天能再多陪我一会儿吗？就一小会儿。', '软软地小声请求'),
    _l('yen-t3-clingy-40', 'en', 3, 'clingy', 40, 'I start missing you the second you look away, you know.', '你一移开视线，我就开始想你了，你知道吗。', '黏黏地小声撒娇'),
    _l('yen-t3-clingy-65', 'en', 3, 'clingy', 65, "What are you doing right now? I've been waiting, so tell me everything.", '你现在在做什么呢？我一直在等，所以都告诉我嘛。', '轻轻地撒娇追问'),
    _l('yen-t3-clingy-90', 'en', 3, 'clingy', 90, "Don't go yet, okay? Just five more minutes, and then maybe five more.", '先别走嘛，好不好？再五分钟，然后也许再来五分钟。', '软软地不肯放手'),
    _l('yen-t3-jealous-15', 'en', 3, 'jealous', 15, 'What were you looking at just now? I want to know too.', '刚才你在看什么呢？我也想知道。', '轻轻地小声追问'),
    _l('yen-t3-jealous-40', 'en', 3, 'jealous', 40, 'That smile a second ago... who was it for? Show it to me too.', '刚才那个笑容……是对谁的？也让我看看嘛。', '委屈地小声嘀咕'),
    _l('yen-t3-jealous-65', 'en', 3, 'jealous', 65, "When you're with me, could you think only about me? Only me.", '和我在一起的时候，可以只想着我吗？只想着我。', '撒娇里带点认真'),
    _l('yen-t3-jealous-90', 'en', 3, 'jealous', 90, 'I only want you looking at me, you know. Is that really too much to ask?', '我只想要你看着我，你知道吗。这个要求真的过分吗？', '甜甜地要个承诺'),
    _l('yen-t3-possessive-15', 'en', 3, 'possessive', 15, 'Keep looking at me today too, okay?', '今天也要一直看着我哦，好吗？', '慢慢地说给你听'),
    _l('yen-t3-possessive-40', 'en', 3, 'possessive', 40, "You're mine. I could say that every day and never get tired of it.", '你是我的。这句话我每天都想说，说多久都不会腻。', '甜甜地宣布占有'),
    _l('yen-t3-possessive-65', 'en', 3, 'possessive', 65, "Only me, okay? You're not allowed to look anywhere else.", '只准看我，好吗？不许看别的地方。', '笑着低低地施压'),
    _l('yen-t3-possessive-90', 'en', 3, 'possessive', 90, "You belong to me, so stay right here with me. Don't go anywhere, okay?", '你是属于我的，所以就待在我身边。哪里都不许去哦。', '柔和却不容反驳'),
    _l('yen-t3-watch-15', 'en', 3, 'watch', 15, "You know I'm always watching you, right?", '你知道我一直都在看着你吧？', '安静地一直注视'),
    _l('yen-t3-watch-40', 'en', 3, 'watch', 40, "I heard that little sigh just now. What's wrong?", '刚才那声轻轻的叹气，我听见了。怎么了？', '温柔地反复确认'),
    _l('yen-t3-watch-65', 'en', 3, 'watch', 65, 'I notice every little thing about you. Every single one.', '你的每一件小事我都注意到。每一件。', '温柔到有点发毛'),
    _l('yen-t3-watch-90', 'en', 3, 'watch', 90, "You can't hide from me, okay? I'll always be watching you.", '你是躲不开我的视线的，好吗？我会一直看着你。', '笑着不肯让步'),
    _l('yen-t3-sweet-15', 'en', 3, 'sweet', 15, 'I like you the most today too.', '今天也是最最最喜欢你哦。', '甜得让人无法拒绝'),
    _l('yen-t3-sweet-40', 'en', 3, 'sweet', 40, "I'll say it in my softest voice, so... like me a little more, okay?", '我用最温柔的声音说哦，所以……再多喜欢我一点点，好吗？', '软软地小声撒娇'),
    _l('yen-t3-sweet-65', 'en', 3, 'sweet', 65, 'I like you this much, so you have to like me exactly the same, okay?', '我都这么喜欢你了，所以你也要一样喜欢我，好吗？', '轻声地撒娇坚持'),
    _l('yen-t3-sweet-90', 'en', 3, 'sweet', 90, "I'm giving you all of my heart, so can I have all of yours too?", '我把整颗心都给你了，那你的心也可以全部给我吗？', '声音放轻地坚持'),
    _l('yzh-t4-clingy-15', 'zh', 4, 'clingy', 15, '你今天都没怎么理我呢……我安静地在这里等一等好了。', '', '安静地小声撒娇'),
    _l('yzh-t4-clingy-40', 'zh', 4, 'clingy', 40, '我不会吵你的，你就让我待在旁边看着你，好不好？', '', '乖巧地黏着不放'),
    _l('yzh-t4-clingy-65', 'zh', 4, 'clingy', 65, '你知道吗，我数了今天你叫我的次数，比昨天少了一次呢。', '', '平静地报出数字'),
    _l('yzh-t4-clingy-90', 'zh', 4, 'clingy', 90, '我一直在这里哦，一直、一直……你回来的时候，会不会第一个看见我呢？', '', '笑着轻声低气压'),
    _l('yzh-t4-jealous-15', 'zh', 4, 'jealous', 15, '……你刚才，是在跟谁说话呀？我只是随便问问哦。', '', '笑着轻轻试探'),
    _l('yzh-t4-jealous-40', 'zh', 4, 'jealous', 40, '你刚才笑了呢，是在想谁？', '', '笑容淡下来的低问'),
    _l('yzh-t4-jealous-65', 'zh', 4, 'jealous', 65, '没关系，我不问了……反正你心里想的那个人，我大概也能猜到一点点。', '', '越平静越渗人'),
    _l('yzh-t4-jealous-90', 'zh', 4, 'jealous', 90, '我没有生气哦……只是从刚才开始，笑起来好像有点难了呢，你帮我看看是为什么？', '', '温柔得有点发冷'),
    _l('yzh-t4-possessive-15', 'zh', 4, 'possessive', 15, '不管你去哪里，都要记得有我在等你哦。', '', '软软地小声宣示'),
    _l('yzh-t4-possessive-40', 'zh', 4, 'possessive', 40, '你属于我的这件事，我希望你也和我一样，记得清清楚楚。', '', '平静地不容反驳'),
    _l('yzh-t4-possessive-65', 'zh', 4, 'possessive', 65, '我已经想好了，以后的每一个明天都留给你……你也一样，好不好？', '', '温柔而不容拒绝'),
    _l('yzh-t4-possessive-90', 'zh', 4, 'possessive', 90, '永远这个词，我从认识你那天就开始练习了哦。你看，现在已经说得很顺了呢。', '', '笑意不达眼底'),
    _l('yzh-t4-watch-15', 'zh', 4, 'watch', 15, '你知道吗，你转头的时候，我其实一直在看着哦。', '', '突然安静地盯'),
    _l('yzh-t4-watch-40', 'zh', 4, 'watch', 40, '你今天叹了三次气呢……我全都数着的。', '', '平静地一条条细数'),
    _l('yzh-t4-watch-65', 'zh', 4, 'watch', 65, '你刚才那一下犹豫，我看见了哦——不用告诉我你在想什么，我来猜。', '', '盯着你慢慢说'),
    _l('yzh-t4-watch-90', 'zh', 4, 'watch', 90, '你放心做你的事就好，我不会打扰你的……只是一直看着，一直看着而已。', '', '毛骨悚然的平静'),
    _l('yzh-t4-sweet-15', 'zh', 4, 'sweet', 15, '今天也最喜欢你了哦……只是，有一点点不放心呢。', '', '甜甜地垂着眼'),
    _l('yzh-t4-sweet-40', 'zh', 4, 'sweet', 40, '我会一直记得你说过的每一句话哦，连你随口说的那些也是。', '', '温柔到有点发毛'),
    _l('yzh-t4-sweet-65', 'zh', 4, 'sweet', 65, '晚安之前，可以告诉我你今天都见了谁吗？只是想知道，一点都不急哦。', '', '笑着软软施压'),
    _l('yzh-t4-sweet-90', 'zh', 4, 'sweet', 90, '你睡着的时候，我也会在心里跟你说话的哦……第二天记得告诉我，有没有听到呢。', '', '轻声细语地发毛'),
    _l('yja-t4-clingy-15', 'ja', 4, 'clingy', 15, 'ねぇ、今日はあんまり構ってくれないんだね……わたし、ここで静かに待ってるよ。', '呐，今天你都不怎么理我呢……我就在这里安静地等着哦。', '安静地小声撒娇'),
    _l('yja-t4-clingy-40', 'ja', 4, 'clingy', 40, '邪魔しないからね。ただ、そばにいさせてくれたら、それだけでいいの。', '我不会打扰你的。只是，让我待在你身边，这样就够了。', '乖巧地黏着不放'),
    _l('yja-t4-clingy-65', 'ja', 4, 'clingy', 65, 'ねぇ、今日あなたがわたしを呼んだ回数、昨日より一回少なかったよ……ずっと数えてたの。', '呐，今天你叫我的次数，比昨天少了一次哦……我一直在数着呢。', '平静地报出数字'),
    _l('yja-t4-clingy-90', 'ja', 4, 'clingy', 90, 'わたし、待つの得意なの。あなたが帰ってくるまで、ずうっとここにいるね。だから、一番に会いに来てね♡', '我呀，很擅长等待的。在你回来之前，我会一直一直在这里哦。所以，要第一个来见我哦♡', '笑着轻声低气压'),
    _l('yja-t4-jealous-15', 'ja', 4, 'jealous', 15, '……ねぇ、さっき誰と話してたの？ ただ、ちょっと気になっただけだよ。', '……呐，你刚才在跟谁说话？只是，有一点点在意而已哦。', '笑着轻轻试探'),
    _l('yja-t4-jealous-40', 'ja', 4, 'jealous', 40, 'さっき笑ってたよね。……だれのこと、考えてたの？', '你刚才笑了呢。……在想谁呀？', '笑容淡下来的低问'),
    _l('yja-t4-jealous-65', 'ja', 4, 'jealous', 65, '怒ってないよ、ほんとだよ。ただ、笑い方がいつもとちょっと違ったから。', '我没有生气哦，真的。只是，你笑的样子和平时有点不一样。', '越平静越渗人'),
    _l('yja-t4-jealous-90', 'ja', 4, 'jealous', 90, '大丈夫、なにも聞かないよ。……でもね、さっきからあなたの声が遠く聞こえるの。どうしてかな。', '没关系，我什么都不问哦。……可是呢，从刚才起你的声音听起来有点远。是为什么呢。', '温柔得有点发冷'),
    _l('yja-t4-possessive-15', 'ja', 4, 'possessive', 15, 'どこに行っても、帰ってくる場所はここだよって、忘れないでね。', '不管你去哪里，都要记得，回来的地方是这里哦。', '软软地小声宣示'),
    _l('yja-t4-possessive-40', 'ja', 4, 'possessive', 40, 'あなたはわたしのものだって、わたしだけは忘れないからね……ずっと。', '你是属于我的这件事，只有我绝不会忘记哦……永远。', '平静地不容反驳'),
    _l('yja-t4-possessive-65', 'ja', 4, 'possessive', 65, '明日も、あさっても、その先もずっと……ぜんぶ、わたしがもらっていいよね？', '明天也好，后天也好，再以后也是……全部都可以交给我吧？', '温柔而不容拒绝'),
    _l('yja-t4-possessive-90', 'ja', 4, 'possessive', 90, 'ずっとって言葉、あなたに言うために毎日練習してるの。ねぇ、聞いてくれる？', '「永远」这个词，我每天都有练习，就为了说给你听哦。呐，你愿意听吗？', '笑意不达眼底'),
    _l('yja-t4-watch-15', 'ja', 4, 'watch', 15, 'ねぇ、知ってる？ あなたが振り向くとき、いつもわたし見てるんだよ。', '呐，你知道吗？你回头的时候，我一直都在看着哦。', '突然安静地盯'),
    _l('yja-t4-watch-40', 'ja', 4, 'watch', 40, '今日、ため息ついたの三回だよ。ぜんぶ、数えてるんだからね。', '今天你叹气了三次哦。全部，我都数着呢。', '平静地一条条细数'),
    _l('yja-t4-watch-65', 'ja', 4, 'watch', 65, 'さっきちょっと迷ったでしょ。顔に出てたよ。……考えてること、当ててあげようか？', '刚才你犹豫了一下吧。都写在脸上了哦。……你在想什么，要我猜出来吗？', '盯着你慢慢说'),
    _l('yja-t4-watch-90', 'ja', 4, 'watch', 90, '何も言わなくていいよ。ただ、わたしがずっと見てるってことだけ、覚えててね……ずっと。', '什么都不用说哦。只要记得，我一直在看着你就好了……一直。', '毛骨悚然的平静'),
    _l('yja-t4-sweet-15', 'ja', 4, 'sweet', 15, '今日もだいすきだよ。……でもね、ちょっとだけ心配なの。', '今天也最喜欢你了哦。……可是呢，有一点点不放心。', '甜甜地垂着眼'),
    _l('yja-t4-sweet-40', 'ja', 4, 'sweet', 40, 'あなたの言ったこと、ぜんぶ覚えてるよ。なんとなく言ったことも、ぜんぶね。', '你说过的话，我全部都记得哦。连随口说的那些，也全部。', '温柔到有点发毛'),
    _l('yja-t4-sweet-65', 'ja', 4, 'sweet', 65, 'ねぇ、今日はだれに会ったの？ 怒ってないよ、ただ知りたいだけ……ゆっくりでいいから。', '呐，今天见了谁呀？我没有生气哦，只是想知道而已……慢慢说就好。', '笑着软软施压'),
    _l('yja-t4-sweet-90', 'ja', 4, 'sweet', 90, 'おやすみの前に、わたしの声、ちゃんと覚えておいてね。夢の中でも聞こえるように。', '睡前要好好记住我的声音哦。好让你在梦里也能听见。', '轻声细语地发毛'),
    _l('yen-t4-clingy-15', 'en', 4, 'clingy', 15, "You didn't look at me much today... I'll just wait here quietly, okay?", '你今天都没怎么看我呢……我就在这里安静地等着，好吗？', '安静地小声撒娇'),
    _l('yen-t4-clingy-40', 'en', 4, 'clingy', 40, "I won't bother you. Just let me stay close to you... that's all I need.", '我不会打扰你的。只要让我待在你身边……这样就够了。', '乖巧地黏着不放'),
    _l('yen-t4-clingy-65', 'en', 4, 'clingy', 65, 'I counted how many times you called my name today. It was one less than yesterday.', '我数了今天你叫我名字的次数。比昨天少了一次呢。', '平静地报出数字'),
    _l('yen-t4-clingy-90', 'en', 4, 'clingy', 90, "I remember every single time you've called me. So even when you're far away, I won't feel lonely... okay?", '你每一次叫我的样子，我都记得。所以就算你离得很远，我也不会觉得寂寞哦……好吗？', '笑着轻声低气压'),
    _l('yen-t4-jealous-15', 'en', 4, 'jealous', 15, "Who were you talking to just now? I'm only asking because I'm a little curious.", '你刚才在跟谁说话？我只是有点好奇，才问的哦。', '笑着轻轻试探'),
    _l('yen-t4-jealous-40', 'en', 4, 'jealous', 40, 'You smiled just now. Who were you thinking about?', '你刚才笑了呢。是在想谁？', '笑容淡下来的低问'),
    _l('yen-t4-jealous-65', 'en', 4, 'jealous', 65, "I'm not angry. It's just that your smile looked a little different than usual. That's all.", '我没有生气。只是你的笑容和平时有点不一样。仅此而已哦。', '越平静越渗人'),
    _l('yen-t4-jealous-90', 'en', 4, 'jealous', 90, "It's okay, I won't ask anything. But... your voice has sounded a little far away for a while now. I wonder why?", '没关系，我什么都不问。可是……从刚才起你的声音听起来有点远。是为什么呢？', '温柔得有点发冷'),
    _l('yen-t4-possessive-15', 'en', 4, 'possessive', 15, 'No matter where you go, remember that someone is waiting for you to come home. Okay?', '不管你去哪里，都要记得有人在等你回家哦。好吗？', '软软地小声宣示'),
    _l('yen-t4-possessive-40', 'en', 4, 'possessive', 40, "You're mine—I just want to hear you say it once, out loud. That's all.", '你是我的——我只是想听你亲口说一次。就这样而已。', '平静地不容反驳'),
    _l('yen-t4-possessive-65', 'en', 4, 'possessive', 65, 'Tomorrow, and the day after, and every day after that... can I have all of them? Please?', '明天，后天，还有之后的每一天……都可以全部给我吗？好吗？', '温柔而不容拒绝'),
    _l('yen-t4-possessive-90', 'en', 4, 'possessive', 90, "I've been practicing how to say forever to you, every single day. Will you listen?", '我每天都在练习对你说「永远」，只为了能好好地说出口。你愿意听吗？', '笑意不达眼底'),
    _l('yen-t4-watch-15', 'en', 4, 'watch', 15, "You know, every time you turn your head, I'm watching. Just a little.", '你知道吗，你每次回头的时候，我都看着哦。就只是这样。', '突然安静地盯'),
    _l('yen-t4-watch-40', 'en', 4, 'watch', 40, 'You sighed three times today. I counted all of them.', '你今天叹了三次气哦。我全都数着的。', '平静地一条条细数'),
    _l('yen-t4-watch-65', 'en', 4, 'watch', 65, 'You hesitated just now. I saw it. Want me to guess what you were thinking about?', '你刚才犹豫了一下呢。我看见了哦。要我来猜猜你在想什么吗？', '盯着你慢慢说'),
    _l('yen-t4-watch-90', 'en', 4, 'watch', 90, "Do whatever you need to do. I won't interrupt... I'll just keep watching, and watching, and watching.", '你去做你的事就好。我不会打扰的……只是一直看着，一直看着，一直看着而已。', '毛骨悚然的平静'),
    _l('yen-t4-sweet-15', 'en', 4, 'sweet', 15, "I love you the most today, too. ...But I'm a tiny bit worried, that's all.", '今天也最喜欢你了哦。……只是，有一点点不放心，仅此而已。', '甜甜地垂着眼'),
    _l('yen-t4-sweet-40', 'en', 4, 'sweet', 40, "I'll remember every word you've said to me, even the ones you didn't really mean.", '你对我说过的每一句话我都会记得，连那些你随口说的话也是。', '温柔到有点发毛'),
    _l('yen-t4-sweet-65', 'en', 4, 'sweet', 65, "Before you sleep, could you tell me who you saw today? I'm not upset—I just want to know. Take your time.", '睡前可以告诉我你今天见了谁吗？我没有不高兴，只是想知道而已。慢慢说就好。', '笑着软软施压'),
    _l('yen-t4-sweet-90', 'en', 4, 'sweet', 90, "I'll talk to you in my heart while you sleep. Tomorrow, tell me if you heard me... okay?", '你睡着的时候，我也会在心里跟你说话哦。明天告诉我，有没有听到呢……好吗？', '轻声细语地发毛'),
    _l('yzh-t5-clingy-15', 'zh', 5, 'clingy', 15, '今天也可以一直一直陪着我吗？就一下下……不对，是一直。', '', '软软地撒娇求陪'),
    _l('yzh-t5-clingy-40', 'zh', 5, 'clingy', 40, '你不在的时候，我数着秒等你回来哦，一秒都没有漏掉。', '', '小声黏人地撒娇'),
    _l('yzh-t5-clingy-65', 'zh', 5, 'clingy', 65, '哪里都别去，就待在这里陪我好不好？我保证不吵，只抓着你的袖子。', '', '撒娇里带着坚持'),
    _l('yzh-t5-clingy-90', 'zh', 5, 'clingy', 90, '要是世界上只剩下你和我，我大概会开心到一直傻笑……喵。', '', '甜腻地犯傻撒娇'),
    _l('yzh-t5-jealous-15', 'zh', 5, 'jealous', 15, '刚才你看着别人的时候，我的心跳停了一下……真的只有一下哦。', '', '轻声试探地吃醋'),
    _l('yzh-t5-jealous-40', 'zh', 5, 'jealous', 40, '你刚刚在笑什么呢？不是对我笑的话，我会有一点点在意的。', '', '假装不在意地吃醋'),
    _l('yzh-t5-jealous-65', 'zh', 5, 'jealous', 65, '那个人的名字可以不要再提了吗？我听着，耳朵会一点点垂下来。', '', '委屈地垂下耳朵'),
    _l('yzh-t5-jealous-90', 'zh', 5, 'jealous', 90, '你的眼睛里以后只许有我哦，别的人我都会假装没看见的……喵。', '', '笑着低气压吃醋'),
    _l('yzh-t5-possessive-15', 'zh', 5, 'possessive', 15, '你是我的，这句话我每天都要说一遍，说到你记得为止。', '', '轻飘飘地宣告占有'),
    _l('yzh-t5-possessive-40', 'zh', 5, 'possessive', 40, '我们约好了哦，永远在一起，永远永远，比永远还要再多一点。', '', '甜蜜地许下永远'),
    _l('yzh-t5-possessive-65', 'zh', 5, 'possessive', 65, '从今天开始，你的时间要分我一半……不，全部，好不好嘛。', '', '撒娇里讨要全部'),
    _l('yzh-t5-possessive-90', 'zh', 5, 'possessive', 90, '就算世界翻过来，我也要牵着你的手，一直一直不放开，喵。', '', '认真地许诺不放开'),
    _l('yzh-t5-watch-15', 'zh', 5, 'watch', 15, '我一直在看着你哦，连你刚才叹气的声音都听见了。', '', '安静地注视着你'),
    _l('yzh-t5-watch-40', 'zh', 5, 'watch', 40, '你今天笑了几次，我都偷偷数着呢，一次也没有数错。', '', '笑眯眯地数着你'),
    _l('yzh-t5-watch-65', 'zh', 5, 'watch', 65, '你眨眼睛的样子我都记得，一遍一遍在脑子里回放呢。', '', '温柔又发毛地凝视'),
    _l('yzh-t5-watch-90', 'zh', 5, 'watch', 90, '不管你走到哪里，我的视线都会自己找过去……有点吓人吗？喵。', '', '歪头笑的低气压'),
    _l('yzh-t5-sweet-15', 'zh', 5, 'sweet', 15, '今天也最喜欢你了哦，所以，也只准最喜欢我。', '', '甜甜地索要回应'),
    _l('yzh-t5-sweet-40', 'zh', 5, 'sweet', 40, '乖，把头低下来一点，让我摸摸你的头发，就这样待着别动。', '', '乖顺地提小要求'),
    _l('yzh-t5-sweet-65', 'zh', 5, 'sweet', 65, '我把最喜欢你的那句话练习了一百遍，现在说给你听：最喜欢你了，永远都是，喵。', '', '认真到发毛的甜'),
    _l('yzh-t5-sweet-90', 'zh', 5, 'sweet', 90, '如果醒来发现我不在，你会找我吗？……骗你的，我哪也不去，永远都会在这里等你，喵。', '', '软软地反将一军'),
    _l('yja-t5-clingy-15', 'ja', 5, 'clingy', 15, 'ねぇ、今日はずっと一緒にいてくれる？……ずっとだよ、ずっと。', '呐，今天会一直陪着我吗？……是一直哦，一直。', '猫叫收尾地撒娇'),
    _l('yja-t5-clingy-40', 'ja', 5, 'clingy', 40, 'あなたがいない時間、ずっと指折り数えて待ってたんだよ、にゃ。', '你不在的时间里，我一直掰着手指头数着等你回来哦，喵。', '软软地数着日子'),
    _l('yja-t5-clingy-65', 'ja', 5, 'clingy', 65, 'どこにも行かないで、ここで私と一緒にいてほしいの……お願い、ね？', '哪里都别去，想让你在这里陪着我……拜托了，好不好？', '撒娇式地讨陪伴'),
    _l('yja-t5-clingy-90', 'ja', 5, 'clingy', 90, 'もし世界にあなたと私だけになったら、ずっと笑いっぱなしになっちゃいそう、にゃ。', '如果世界上只剩下你和我，我大概会一直笑个不停呢，喵。', '甜到发毛地笑'),
    _l('yja-t5-jealous-15', 'ja', 5, 'jealous', 15, 'さっき、誰を見てたの？……気のせいならいいんだけど、ちょっとだけ気になるの。', '刚才你在看谁呀？……是我想多了就好，不过有一点点在意。', '小心翼翼地问'),
    _l('yja-t5-jealous-40', 'ja', 5, 'jealous', 40, '今の笑い方、私にじゃないよね？そう思ったら、胸のあたりがきゅってなったの。', '刚才那个笑不是对着我的吧？这么一想，心口就揪了一下。', '温柔地吃闷醋'),
    _l('yja-t5-jealous-65', 'ja', 5, 'jealous', 65, 'その人の話はもうしないで？聞くたびに、耳がしょんぼり垂れちゃうの、にゃ。', '那个人的事可以不要再说了吗？每次听到，耳朵都会失落地垂下来，喵。', '垂着耳朵嘟囔'),
    _l('yja-t5-jealous-90', 'ja', 5, 'jealous', 90, 'あなたの目にはこれから私だけを映していてね……他の人のことは、見なかったことにするから、にゃ。', '你的眼睛里以后只映着我就好……其他人的事，我就当作没看见啦，喵。', '笑着划下界线'),
    _l('yja-t5-possessive-15', 'ja', 5, 'possessive', 15, 'あなたは私のもの、この言葉、毎日言うの。覚えてくれるまで。', '你是我的，这句话我每天都要说，直到你记住为止。', '平平地宣布主权'),
    _l('yja-t5-possessive-40', 'ja', 5, 'possessive', 40, 'ずっと一緒にいようね、永遠に、永遠よりちょっとだけ長く。', '一直在一起吧，永远，比永远还要再长一点点。', '认真许下永远'),
    _l('yja-t5-possessive-65', 'ja', 5, 'possessive', 65, '今日からあなたの時間、半分ちょうだい……ううん、全部ほしいの、にゃ。', '从今天起，你的时间分我一半……不对，我想要全部哦，喵。', '撒娇又贪心地讨要'),
    _l('yja-t5-possessive-90', 'ja', 5, 'possessive', 90, '世界がひっくり返っても、この手だけは離さないからね、ずっとずっと。', '就算世界翻过来，这只手我也不会放开哦，一直一直。', '低声又执着的承诺'),
    _l('yja-t5-watch-15', 'ja', 5, 'watch', 15, 'ずっと見てるよ、さっきのため息の音まで聞こえちゃった。', '一直在看着你哦，连刚才叹气的声音都听到了。', '安静地注视着你'),
    _l('yja-t5-watch-40', 'ja', 5, 'watch', 40, '今日あなたが何回笑ったか、こっそり数えてたの、一回も間違ってないよ。', '今天你笑了几次，我都偷偷数着呢，一次也没数错哦。', '笑眯眯地数着你'),
    _l('yja-t5-watch-65', 'ja', 5, 'watch', 65, 'まばたきの瞬間まで覚えてるの、何度も頭の中で巻き戻してるんだよ。', '连你眨眼的瞬间我都记得，在脑子里一遍遍回放着呢。', '温柔到发毛地回忆'),
    _l('yja-t5-watch-90', 'ja', 5, 'watch', 90, 'あなたがどこにいても、私の視線は勝手に追いかけちゃうの……怖い？にゃ。', '不管你在哪里，我的视线都会自己追过去……害怕了吗？喵。', '歪头笑的低气压'),
    _l('yja-t5-sweet-15', 'ja', 5, 'sweet', 15, '今日も大好きだよ、だから、私だけを大好きでいてね。', '今天也最喜欢你哦，所以，只准最喜欢我。', '甜甜地索要专属'),
    _l('yja-t5-sweet-40', 'ja', 5, 'sweet', 40, 'いい子だから、ちょっとだけ頭を下げて？髪の毛を撫でたいの、じっとしててね。', '乖，头稍微低一点点好不好？想摸摸你的头发，乖乖别动哦。', '乖顺地提小要求'),
    _l('yja-t5-sweet-65', 'ja', 5, 'sweet', 65, '大好きって言葉を百回練習したの、今から言うね。大好き、ずっとずっと、にゃ。', '最喜欢你这句话我练习了一百遍，现在说给你听：最喜欢你，一直一直，喵。', '认真到发毛的甜'),
    _l('yja-t5-sweet-90', 'ja', 5, 'sweet', 90, 'もし起きて私がいなかったら、探してくれる？……うそ、どこにも行かない、ずっとここにいるよ、にゃ。', '如果醒来发现我不在，你会来找我吗？……骗你的，我哪也不去，会一直在这里哦，喵。', '软软地反将一军'),
    _l('yen-t5-clingy-15', 'en', 5, 'clingy', 15, 'Can you stay with me all day today? Just today... and then every day after, okay?', '今天可以一整天都陪着我吗？就今天……然后之后的每一天，好不好？', '软软地撒娇求陪'),
    _l('yen-t5-clingy-40', 'en', 5, 'clingy', 40, "I counted every second until you came back, and I didn't miss a single one.", '你回来的每一秒我都在数，一秒都没有错过。', '小声黏人地撒娇'),
    _l('yen-t5-clingy-65', 'en', 5, 'clingy', 65, "Don't go anywhere, okay? Stay right here with me and let me hold your sleeve.", '哪里都别去，好不好？就待在这里陪着我，让我抓着你的袖子。', '撒娇里带着坚持'),
    _l('yen-t5-clingy-90', 'en', 5, 'clingy', 90, "If the whole world were just you and me, I think I'd just smile forever, nya.", '如果全世界只剩下你和我，我大概会一直笑下去吧，喵。', '甜腻地犯傻撒娇'),
    _l('yen-t5-jealous-15', 'en', 5, 'jealous', 15, "Who were you looking at just now? If it's just my imagination, that's fine... almost.", '刚才你在看谁呀？如果只是我想多了就好……大概吧。', '轻声试探地吃醋'),
    _l('yen-t5-jealous-40', 'en', 5, 'jealous', 40, "That smile wasn't for me, was it? Thinking about it makes my chest feel all tight.", '那个笑不是给我的吧？一想到这个，心口就紧绷绷的。', '假装不在意地吃醋'),
    _l('yen-t5-jealous-65', 'en', 5, 'jealous', 65, 'Can we please not talk about them anymore? Every time, my ears droop a little lower.', '我们可以不再提那个人了吗？每次听到，我的耳朵都会垂得更低一点。', '委屈地垂下耳朵'),
    _l('yen-t5-jealous-90', 'en', 5, 'jealous', 90, "From now on, let only me be reflected in your eyes... everyone else, I'll pretend I never saw them, nya.", '从今以后，让你的眼里只映着我就好……其他人，就当作我没看见，喵。', '笑着低气压吃醋'),
    _l('yen-t5-possessive-15', 'en', 5, 'possessive', 15, "You're mine, and I'm going to say it every single day until you remember.", '你是我的，我每天都要说一遍，直到你记住为止。', '轻飘飘地宣告占有'),
    _l('yen-t5-possessive-40', 'en', 5, 'possessive', 40, "Let's stay together forever, forever and ever, and a little longer than forever.", '一直在一起吧，永远永远，比永远还要再久一点点。', '甜蜜地许下永远'),
    _l('yen-t5-possessive-65', 'en', 5, 'possessive', 65, 'Starting today, half of your time is mine... actually, never mind, I want all of it, nya.', '从今天起，你一半的时间归我……不对，算了，我想要全部，喵。', '撒娇里讨要全部'),
    _l('yen-t5-possessive-90', 'en', 5, 'possessive', 90, "Even if the world flips upside down, I won't let go of this hand, never ever.", '就算世界翻过来，这只手我也不会放开，永远不会。', '认真地许诺不放开'),
    _l('yen-t5-watch-15', 'en', 5, 'watch', 15, "I'm always watching you, you know. I even heard that little sigh just now.", '我一直都在看着你哦，连刚才那声叹气都听见了。', '安静地注视着你'),
    _l('yen-t5-watch-40', 'en', 5, 'watch', 40, "I secretly counted how many times you smiled today, and I didn't get it wrong once.", '今天我偷偷数了你笑了几次，一次都没有数错。', '笑眯眯地数着你'),
    _l('yen-t5-watch-65', 'en', 5, 'watch', 65, 'I remember the exact moment you blink, and I replay it in my head over and over.', '我记得你眨眼的那一瞬间，还在脑子里一遍又一遍地回放。', '温柔又发毛地凝视'),
    _l('yen-t5-watch-90', 'en', 5, 'watch', 90, 'Wherever you go, my eyes find you all on their own... is that a little scary, nya?', '不管你走到哪里，我的眼睛都会自己找到你……有点吓人吗，喵？', '歪头笑的低气压'),
    _l('yen-t5-sweet-15', 'en', 5, 'sweet', 15, 'I love you most today too, so... only love me back, okay?', '今天也最喜欢你了，所以……也只准最喜欢我，好不好？', '甜甜地索要回应'),
    _l('yen-t5-sweet-40', 'en', 5, 'sweet', 40, 'Stay still for a moment, okay? I want to pet your hair, just a little.', '乖，乖乖别动一会儿好不好？想摸摸你的头发，就一下下。', '乖顺地提小要求'),
    _l('yen-t5-sweet-65', 'en', 5, 'sweet', 65, "I practiced the words I love you a hundred times, and now I'll say them: I love you, always and always, nya.", '最喜欢你这句话我练习了一百遍，现在说给你听：最喜欢你，一直一直，喵。', '认真到发毛的甜'),
    _l('yen-t5-sweet-90', 'en', 5, 'sweet', 90, "If you woke up and I wasn't there, would you look for me? ...Just kidding, I'm staying right here, nya.", '如果醒来发现我不在，你会去找我吗？……骗你的，我会一直待在这里，喵。', '软软地反将一军'),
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
}

# Keyword table for inferring a mood from the caller's situation text.
_MOOD_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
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


def weight_clause(weight: Any) -> str:
    value = clamp_weight(weight, 50)
    band = weight_band(value)
    if band == 4:
        return (
            f"本轮档位内力度：{value}%（档位内拉满——把这档的力度开到最大，"
            "但不要越到下一档，也不要越界）"
        )
    if band == 3:
        return f"本轮档位内力度：{value}%（明显加重，让执着更明显一点）"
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


def delivery_prompt(
    line: YandereLine,
    *,
    tier: Any = None,
    weight: Any = 50,
    situation: str = "",
    include_translation: bool = True,
    auto: bool = False,
    extra: Sequence[YandereLine] = (),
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
        parts.append(weight_clause(value))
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
    parts.append(weight_clause(value))
    if situation.strip():
        parts.append(f"可以自然地带一句当前情境：{situation.strip()[:120]}")
    parts.append("规则：" + YANDERE_RULES)
    return "\n".join(parts)


def pretty_line(line: YandereLine) -> str:
    suffix = f"（{line.meaning}）" if line.meaning else ""
    return f"{line.text}{suffix}"


def as_payload(line: YandereLine, *, include_translation: bool = True) -> dict[str, Any]:
    return line.as_payload(include_translation=include_translation)
