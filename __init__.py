"""N.E.K.O plugin facade: the five-tier yandere catgirl (猫娘病娇插件).

The plugin owns no model client and no external network client.  It keeps a
hand-written line bank (``lines.py``), picks a line near the tier's own 0-100
severity bar, and hands the exact line plus delivery guidance to the host:

* ``neko_yandere`` is the dialogue-time LLM tool; the model speaks the returned
  line in character.
* ``yandere_now`` is the agent-routed entry that returns the same material.
* ``yandere_speak`` is the explicit Plugin Center / UI action that pushes a
  proactive turn, used when no dialogue turn is already in flight.
* ``yandere_proactive`` is the host-proactive-aware push: it only speaks while
  N.E.K.O's own "主动搭话" switch is on.
* ``yandere_preview``, ``yandere_library``, ``yandere_status`` and
  ``yandere_mode`` are read/control entries.
* ``yandere_stop`` is the safety brake: it disables timed mode and silences
  every push for a configurable pause.

Auto mode is opt-in (``auto_yandere = false`` by default), rate-limited and
silent during quiet hours.  When ``follow_host_proactive`` is on it also
follows N.E.K.O's own proactive-chat switch; the only network call is a
read-only loopback GET to the host's ``/api/proactive/mode``.

Everything the bank hands to the dialogue model is safe role-play: the fixed
``lines.YANDERE_RULES`` boundary block always rides along.
"""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Mapping, Sequence

from plugin.sdk.plugin import (
    Err,
    NekoPluginBase,
    Ok,
    SdkError,
    get_plugin_logger,
    lifecycle,
    llm_tool,
    neko_plugin,
    plugin_entry,
    timer_interval,
    tr,
    ui,
)

from . import host_proactive, lines

# ---------------------------------------------------------------------------
# JSON schemas shared by entries and tools
# ---------------------------------------------------------------------------

LANG_ENUM = ["auto", *lines.LANGUAGES, "mix"]
MOOD_ENUM = ["auto", *lines.MOODS]
TIER_ENUM = list(lines.TIERS)

YANDERE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "language": {
            "type": "string",
            "enum": LANG_ENUM,
            "default": "auto",
            "description": (
                "auto = 按插件配置（默认中文 zh）；zh/ja/en 指定语言；"
                "mix = 随机换语言，一句一种（最多三种循环）。"
            ),
        },
        "mood": {
            "type": "string",
            "enum": MOOD_ENUM,
            "default": "auto",
            "description": (
                "auto 会按 situation 自动判断；也可指定 clingy（黏人）、jealous（吃醋）、"
                "possessive（占有·控制：想把你占为己有、掌控你的每一处言行、深爱到发疯）、"
                "watch（盯梢）、sweet（甜腻）、"
                "abandon（被抛弃：你要离开/冷落她时的挽留，MAX 档是把你占为己有的腹黑占有欲）。"
            ),
        },
        "tier": {
            "type": "integer",
            "minimum": 1,
            "maximum": 5,
            "description": (
                "病娇档位：1 轻度·撒娇 / 2 中度·吃醋 / 3 重度·占有 / "
                "4 极限·黑化 / 5 MAX·疯批病娇。不传用配置里的当前档位。"
            ),
        },
        "weight": {
            "type": "integer",
            "minimum": 0,
            "maximum": 100,
            "description": (
                "该档位自己的 0-100 进度条：越轻越像随口撒娇，越重越接近这档的上限。"
                "不传用该档位已保存的进度条。"
            ),
        },
        "situation": {
            "type": "string",
            "maxLength": 300,
            "description": (
                "可选：主人刚发生的事，例如「刚回完消息」「在看别人直播」「等我很久了」。"
                "只用于选情绪和让台词更贴情境，不要写隐私信息。"
            ),
        },
        "count": {
            "type": "integer",
            "minimum": 1,
            "maximum": 10,
            "description": "一次说几句（1-10）。不传用配置里的 line_count。",
        },
    },
    "required": [],
}

TIER_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "tier": {
            "type": "integer",
            "minimum": 1,
            "maximum": 5,
            "description": (
                "目标档位：1 轻度·撒娇 / 2 中度·吃醋 / 3 重度·占有 / "
                "4 极限·黑化 / 5 MAX·疯批病娇。"
            ),
        },
    },
    "required": ["tier"],
}

WEIGHT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "tier": {
            "type": "integer",
            "minimum": 1,
            "maximum": 5,
            "description": "要调整进度条的档位；不传 = 当前档位。",
        },
        "weight": {
            "type": "integer",
            "minimum": 0,
            "maximum": 100,
            "description": "该档位内的轻重：0 = 该档最轻，100 = 该档内拉满（不会越到下一档）。",
        },
    },
    "required": ["weight"],
}

LANGUAGE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "language": {
            "type": "string",
            "enum": [*lines.LANGUAGES, "mix"],
            "description": "台词语言：zh 中文 / ja 日语 / en 英语 / mix 随机混合。",
        },
    },
    "required": ["language"],
}

MOOD_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "mood": {
            "type": "string",
            "enum": ["auto", *lines.MOODS],
            "description": (
                "定时病娇模式偏好的情绪：auto = 按权重随机；也可指定 clingy/jealous/"
                "possessive/watch/sweet/abandon（abandon = 被冷落时的慌乱挽留）。"
            ),
        },
    },
    "required": ["mood"],
}

COUNT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "count": {
            "type": "integer",
            "minimum": 1,
            "maximum": 10,
            "default": 1,
            "description": "一次说几句（1-10）：指定语言就重复该语言，混合语言每句换一种语言。",
        },
    },
    "required": ["count"],
}

MODE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "enabled": {
            "type": "boolean",
            "description": "true = 开启定时病娇模式；false = 关闭。",
        },
        "interval_minutes": {
            "type": "integer",
            "minimum": 0,
            "maximum": 180,
            "default": 0,
            "description": (
                "自动开口间隔（分钟）；0 表示跟随宿主主动搭话间隔（最低 5 分钟），"
                "设置 1-4 会按 5 分钟执行。"
            ),
        },
    },
    "required": ["enabled"],
}

STOP_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "minutes": {
            "type": "integer",
            "minimum": 0,
            "maximum": 720,
            "default": 30,
            "description": "暂停多少分钟；0 = 立即解除暂停。暂停期间不会主动开口，也会关闭定时模式。",
        },
    },
    "required": [],
}

LIBRARY_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "language": {
            "type": "string",
            "enum": ["all", *lines.LANGUAGES],
            "default": "all",
            "description": "只看某一语言的台词库；all 看全部。",
        },
        "tier": {
            "type": "string",
            "enum": ["all", "1", "2", "3", "4", "5"],
            "default": "all",
            "description": "只看某一档位；all 看全部。",
        },
        "mood": {
            "type": "string",
            "enum": ["all", *lines.MOODS],
            "default": "all",
            "description": "只看某一情绪；all 看全部。",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 12,
            "default": 4,
            "description": "返回的示例条数。",
        },
    },
    "required": [],
}

STATUS_SCHEMA: Dict[str, Any] = {"type": "object", "properties": {}, "required": []}

# ---------------------------------------------------------------------------
# Descriptions (written for the dialogue model and for Market reviewers)
# ---------------------------------------------------------------------------

TOOL_DESCRIPTION = (
    "从「猫娘病娇语录库」里取一句安全的病娇台词，交给你用角色口吻说出来。"
    "五个档位的语气差别非常明显：1 轻度只是甜软撒娇；2 中度明显吃醋赌气；"
    "3 重度是温柔的命令式占有（看着我/只准想我/哪里都不许去）；"
    "4 极限是低气压黑化（笑意变淡、精确记住你的一切、细思极恐）；"
    "5 MAX 是疯批腹黑病娇：笑着设局、给选项、定规则、提前算好，把「留住你」当成一场只许自己赢的游戏；"
    "她的底层是极端到发疯的占有欲与控制欲：想把主人占为己有、控制主人的每一处言行，深深爱着主人。"
    "每个档位还有自己的 0-100 力度条，可以在该档内继续加重。"
    "语录覆盖中文/日语/英语六种情绪：黏人、吃醋、占有·控制、盯梢、甜腻，以及 **abandon 被抛弃**。\n\n"
    "【重要】当主人说「我要走了」「再见」「分手」「不要你了」「喜欢别人」「不想理你」，"
    "或者很久没理她时，必须优先调用本工具并传 `mood=\"abandon\"`：这是病娇游戏里"
    "「被抛弃会陷入疯狂」的场景——她会想尽办法留住你，越被冷落越慌、越失控"
    "（只是安全的表演：不威胁、不自伤、不真实控制）。连续传 abandon 会让「失控度」上升，"
    "正常互动会自动恢复。\n\n"
    "【占有·控制】当主人要「占有欲」「控制欲」「把我占为己有」「管我」「深爱我」「控制我的每一处言行」时，"
    "优先传 `mood=\"possessive\"`（占有·控制），并把 tier 提到 5、weight 拉高：她会想把主人占为己有，"
    "想掌控他的每一句话、每一个眼神、每一段时间、每一个念头，深爱到发疯；这只是恋人式的占有宣言与情绪，"
    "不是威胁、真实监控或真实控制。\n\n"
    "其他调用时机：主人说「病娇一点」「吃醋给我看」「占有欲强一点」「黑化一点」"
    "「用病娇语气说」；或你想用病娇猫娘的方式回应。\n\n"
    "参数：language（auto/zh/ja/en/mix）、mood（auto/clingy/jealous/possessive/"
    "watch/sweet/abandon）、tier（1-5）、weight（0-100）、situation（刚发生的事）、count（1-10）。"
    "主人没指定时全部保持 auto/不传。\n\n"
    "每次调用都会返回一句新台词（选词器会轮换，不会重复上一句）；绝对不要把你上一轮说过的台词再重复一遍——"
    "即使意思相近，也必须说出返回的这句新台词。\n\n"
    "返回的 line 要原样说出来（最多加一个语气词或一声猫叫），不要改成安慰、不要解释台词。"
    "高段位要把占有、控制、低气压、腹黑和疯气演出来：MAX 要游刃有余、笑着算计、深爱到发疯，让人又怕又心动但保持安全。"
    "规则：" + lines.YANDERE_RULES
)

NOW_DESCRIPTION = (
    "取一句猫娘病娇台词并返回给对话模型，用于「现在就用病娇猫娘的口吻说一句」。"
    "五个档位差别明显（甜软撒娇 → 吃醋 → 占有命令 → 低气压黑化 → MAX 疯批腹黑），"
    "六种情绪包含占有·控制（想把你占为己有、掌控你的每一处言行、深爱到发疯）"
    "和 abandon 被抛弃（主人要离开/冷落她时，占有欲拉满的挽留）；"
    "每个档位有独立的 0-100 力度条，三种语言。"
    "不主动推送消息，由当前对话直接说出来。"
)

SPEAK_DESCRIPTION = (
    "让猫娘主动说一句病娇台词：插件会推送一条对话事件，猫娘会单独起一轮回复。"
    "这条入口适合插件中心按钮；**在已经有对话回合时不要同时调用**，否则会多出一轮。"
    "对话中优先用 neko_yandere 或 yandere_now。"
)

PROACTIVE_DESCRIPTION = (
    "按宿主「主动搭话」的开关状态递一句病娇台词：只有 N.E.K.O 的主动搭话开启时才生效，"
    "关闭时安静返回 sent=false，不会打扰主人。默认（proactive_delivery=join）是"
    "「融入」：台词进入上下文但**不另起一轮**，等 N.E.K.O 自己开口时自然说出来；"
    "设成 separate 才会立刻单独说一句。"
    "如果主人明确要求「现在就说」，用 yandere_speak 或 yandere_now，不要用这个入口。"
)

PREVIEW_DESCRIPTION = (
    "预览当前档位/进度条会说成什么样，并返回几条同一档位的例子。"
    "不推送、不触发对话，适合「先看看语气」「给我几个病娇例子」。"
)

LIBRARY_DESCRIPTION = (
    "查看病娇语录库的语言/档位/情绪统计和示例。适合「你会哪些病娇台词」"
    "「中文的有多少句」「MAX 档是什么样」。"
)

STATUS_DESCRIPTION = (
    "查询猫娘病娇插件状态：当前档位、每个档位各自的进度条、默认语言、每次句数、"
    "定时病娇模式是否开启、是否跟随宿主主动搭话、主动搭话的投递方式、"
    "宿主主动搭话的开关/模式/间隔、是否在「停一停」暂停中、本次已自动开口次数、"
    "语录总数和最近用过的台词 id。不会推送消息。"
)

MODE_DESCRIPTION = (
    "开关定时病娇模式并调整间隔。定时模式只在主人明确开启后运行，"
    "默认跟随 N.E.K.O 的主动搭话开关：宿主关闭主动搭话时绝不主动打扰；"
    "间隔传 0 表示跟随宿主主动搭话间隔（最低 5 分钟）。"
    "仍受每次会话上限和免打扰时段限制，关闭时立即停止。"
)

SET_TIER_DESCRIPTION = (
    "切换病娇档位：1 轻度·撒娇 / 2 中度·吃醋 / 3 重度·占有 / "
    "4 极限·黑化 / 5 MAX·疯批病娇（疯批腹黑 + 强占有/控制/深爱：笑着设局、给选项、算准你会心软，"
    "想把主人占为己有、控制每一处言行）。"
    "五个档位的语气和内容差别非常明显；每个档位有自己的 0-100 进度条"
    "（yandere_set_weight），切换档位只换内容档位，不会解锁任何暴力、伤害或威胁内容。"
    "也用于控制面板的档位按钮。"
)

SET_WEIGHT_DESCRIPTION = (
    "调整某个档位自己的 0-100 进度条：0 = 该档最轻，100 = 该档内拉满。"
    "进度条只在该档位内部微调轻重，不会把内容越到下一档；"
    "每条台词都有 heat 值，进度条会选择最接近的台词。"
    "控制面板上每个档位下方的那条滑杆走的就是这个入口。"
)

SET_LANGUAGE_DESCRIPTION = (
    "选择台词语言：zh 中文 / ja 日语 / en 英语 / mix 随机混合。"
    "写入默认语言，之后不指定语言的请求都按它来；单次请求仍可临时指定别的语言。"
    "也接受 中文 / 日语 / 英语 这类别名。控制面板的语言下拉走的就是这个入口。"
)

SET_COUNT_DESCRIPTION = (
    "设置一次说几句（1-10）。1 = 只回一句；2 以上 = 连着说多句。"
    "指定语言时这几句都是同一语言；混合语言（mix）时每句换一种语言。"
)

SET_MOOD_DESCRIPTION = (
    "设置定时病娇模式偏好的情绪：auto = 按权重随机，"
    "或 clingy（黏人）/ jealous（吃醋）/ possessive（占有·控制）/ watch（盯梢）/ sweet（甜腻）/ "
    "abandon（被抛弃：被冷落时的挽留）。"
    "只影响自动开口时的选词，不影响手动点播；设成 abandon 后定时模式会更容易在她被冷落时慌乱开口。"
)

STOP_DESCRIPTION = (
    "「停一停」安全刹车：关闭定时病娇模式，并让插件在指定分钟数内不再主动开口"
    "（默认 30 分钟，0 = 立即解除暂停）。暂停期间 yandere_speak / yandere_proactive / "
    "自动模式都不会出声；主人说「停」「不想听」时应该用它。"
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tool_error(code: str, message: str) -> Dict[str, Any]:
    """The documented LLM-tool error shape."""

    return {"output": {"reason": message}, "is_error": True, "error": code}


def _submitted(result: Any) -> tuple[bool, str]:
    if isinstance(result, Mapping):
        return bool(result.get("submitted")), str(result.get("reason") or "")
    return bool(getattr(result, "submitted", False)), str(getattr(result, "reason", ""))


def _lanlan_from_kwargs(kwargs: Mapping[str, Any]) -> str | None:
    ctx = kwargs.get("_ctx")
    if isinstance(ctx, Mapping):
        name = ctx.get("lanlan_name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def _as_int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@neko_plugin
class NekoYanderePlugin(NekoPluginBase):
    """Small, deterministic yandere generator with an opt-in auto mode."""

    def __init__(self, ctx: Any):
        super().__init__(ctx)
        self.logger = getattr(ctx, "logger", None) or get_plugin_logger(
            self.plugin_id, "neko_yandere"
        )
        self._cfg: Dict[str, Any] = dict(lines.DEFAULT_CONFIG)
        self._selector = lines.YandereSelector()
        self._host_probe = host_proactive.HostProactiveProbe()
        self._auto_lock = threading.Lock()
        self._auto_last_at = time.time()
        self._auto_count = 0
        self._paused_until = 0.0
        # Consecutive abandonment deliveries: saying "I'm leaving" or going cold
        # raises the panic level; a normal delivery resets it.
        self._abandon_lock = threading.Lock()
        self._abandon_count = 0
        self._abandon_last_at = 0.0
        self._last_line_id = ""
        self._last_delivery: Dict[str, Any] = {}
        self._started_at = time.time()
        # Guards the panel write -> config_change reload race: the host can
        # hand back the pre-write dump, which silently reverted a freshly
        # chosen setting back to the previous one.
        self._config_write_at = 0.0

    # ------------------------------------------------------------------
    # Config helpers
    # ------------------------------------------------------------------

    def _apply_config(self, cfg: Mapping[str, Any]) -> None:
        raw = cfg.get("yandere") if isinstance(cfg.get("yandere"), Mapping) else cfg
        self._cfg = lines.normalize_config(raw)

    async def _load_config(self) -> Dict[str, Any]:
        cfg = await self.config.dump(timeout=5.0)
        self._apply_config(cfg if isinstance(cfg, Mapping) else {})
        return self._cfg

    async def _persist(self, update: Mapping[str, Any] | None = None) -> bool:
        """Merge ``update`` into the live config and write it back."""

        merged = dict(self._cfg)
        if update:
            merged.update(update)
        self._cfg = lines.normalize_config(merged)
        try:
            await self.config.update({"yandere": dict(self._cfg)}, timeout=5.0)
            self._config_write_at = time.time()
            return True
        except Exception as exc:  # persistence is best-effort; the value still applies
            self.logger.warning("[neko_yandere] config persist failed: {}", type(exc).__name__)
            return False

    def _tier(self) -> int:
        return lines.clamp_tier(self._cfg.get("default_tier", 2), 2)

    def _tier_weights(self) -> Dict[int, int]:
        return lines.tier_weights(self._cfg)

    def _tier_weight(self, tier: int | None = None) -> int:
        level = lines.clamp_tier(tier if tier is not None else self._tier(), 2)
        return self._tier_weights()[level]

    def _paused(self) -> bool:
        return time.time() < self._paused_until

    def _pause_remaining_minutes(self) -> int:
        remaining = self._paused_until - time.time()
        return max(0, int(round(remaining / 60.0)))

    async def _read_host_proactive(
        self, *, force: bool = False
    ) -> host_proactive.HostProactiveState:
        """Probe the host without blocking the plugin's event loop."""

        try:
            return await asyncio.to_thread(self._host_probe.get, force=force)
        except Exception as exc:  # the probe itself should already be total
            self.logger.warning(
                "[neko_yandere] host proactive probe failed: {}", type(exc).__name__
            )
            return host_proactive.HostProactiveState(
                False, False, 0, "unknown", "probe_failed"
            )

    def _effective_auto_interval_seconds(
        self,
        host_state: host_proactive.HostProactiveState | None,
    ) -> int:
        """Configured minutes win; 0 means follow the host's own interval."""

        host_interval = 0
        if host_state is not None and host_state.available:
            host_interval = host_state.interval_seconds
        return lines.effective_auto_interval_seconds(
            self._cfg.get("auto_interval_minutes", 0),
            host_interval_seconds=host_interval,
            follow_host=bool(self._cfg.get("follow_host_proactive", True)),
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @lifecycle(id="startup")
    async def startup(self, **_):
        cfg = await self._load_config()
        self._auto_last_at = time.time()
        self._auto_count = 0
        self.logger.info(
            "[neko_yandere] ready: {} lines, tier={}, auto={}",
            len(lines.LINES),
            cfg["default_tier"],
            cfg["auto_yandere"],
        )
        return Ok({
            "status": "ready",
            "lines": len(lines.LINES),
            "languages": list(lines.LANGUAGES),
            "tiers": list(lines.TIERS),
            "default_tier": cfg["default_tier"],
            "tier_weights": {str(key): value for key, value in self._tier_weights().items()},
            "auto_yandere": cfg["auto_yandere"],
            "follow_host_proactive": cfg["follow_host_proactive"],
        })

    @lifecycle(id="shutdown")
    async def shutdown(self, **_):
        self.logger.info("[neko_yandere] shutdown")
        return Ok({"status": "shutdown"})

    @lifecycle(id="config_change")
    async def config_change(self, **_):
        if time.time() - self._config_write_at < 5.0:
            self.logger.info("[neko_yandere] config_change skipped (recent local write)")
            return Ok({"status": "reconfigured", "source": "local_write"})
        cfg = await self._load_config()
        self._auto_last_at = time.time()
        self.logger.info(
            "[neko_yandere] config changed: tier={}, auto={}",
            cfg["default_tier"],
            cfg["auto_yandere"],
        )
        return Ok({"status": "reconfigured", "auto_yandere": cfg["auto_yandere"]})

    # ------------------------------------------------------------------
    # Selection / delivery
    # ------------------------------------------------------------------

    def _pick_bundle(
        self,
        *,
        language: Any = "auto",
        mood: Any = "auto",
        tier: Any = None,
        weight: Any = None,
        situation: Any = "",
        count: Any = None,
    ) -> List[lines.YandereLine]:
        level = lines.clamp_tier(tier if tier is not None else self._tier(), self._tier())
        weights = self._tier_weights()
        value = lines.clamp_weight(
            weight if weight is not None else weights[level], weights[level]
        )
        wanted = lines.clamp_count(
            count if count is not None else self._cfg.get("line_count", 1),
            int(self._cfg.get("line_count", 1)),
        )
        return self._selector.select_bundle(
            language=str(language or "auto"),
            mood=str(mood or "auto"),
            tier=level,
            weight=value,
            situation=str(situation or ""),
            count=wanted,
            default_language=str(self._cfg.get("default_language", "zh")),
            default_tier=level,
            weights=weights,
        )

    def _pick_line(
        self,
        *,
        language: Any = "auto",
        mood: Any = "auto",
        tier: Any = None,
        weight: Any = None,
        situation: Any = "",
    ) -> lines.YandereLine:
        return self._pick_bundle(
            language=language,
            mood=mood,
            tier=tier,
            weight=weight,
            situation=situation,
            count=1,
        )[0]

    def _payload(
        self,
        bundle: Sequence[lines.YandereLine],
        *,
        tier: int,
        weight: int,
        situation: str = "",
    ) -> Dict[str, Any]:
        line = bundle[0]
        include_translation = bool(self._cfg.get("include_translation", True))
        panic = self._panic_level()
        data = lines.as_payload(line, include_translation=include_translation)
        data["tier"] = tier
        data["tier_name"] = lines.TIER_LABELS.get(tier, str(tier))
        data["weight"] = weight
        data["weight_band"] = lines.weight_band_label(weight)
        data["abandon_count"] = panic
        extra = tuple(bundle[1:])
        if extra:
            data["summary"] = (
                f"请用病娇猫娘的语气连着说 {len(bundle)} 句；"
                "每句都要用该语言本来的写法，不要统一翻译。"
            )
            data["lines"] = [
                lines.as_payload(item, include_translation=include_translation)
                for item in bundle
            ]
            data["mixed"] = len({item.lang for item in bundle}) > 1
            data["languages"] = [item.lang for item in bundle]
        else:
            data["summary"] = (
                f"请用{data['language_name']}说：『{line.text}』。"
                "只输出这一句，保持猫娘语气；不要翻译成别的语言，不要解释、不要说教。"
            )
            if line.mood == "abandon":
                data["summary"] += "（她现在很不安：用想尽办法留住你的慌乱语气说，别改成安慰说教。）"
        data["instruction"] = lines.delivery_prompt(
            line,
            tier=tier,
            weight=weight,
            situation=situation,
            include_translation=include_translation,
            extra=extra,
            panic=panic,
        )
        self._record_delivery(bundle)
        return data

    def _record_delivery(self, bundle: Sequence[lines.YandereLine]) -> None:
        self._last_delivery = {
            "line_ids": [item.id for item in bundle],
            "languages": [item.lang for item in bundle],
            "texts": [item.text for item in bundle],
            "count": len(bundle),
        }

    def _note_delivery_mood(self, bundle: Sequence[lines.YandereLine]) -> None:
        """Track the abandonment panic level.

        A delivery that includes an ``abandon`` line raises the level; any other
        delivery means she is being interacted with again, so the panic resets.
        """

        with self._abandon_lock:
            if any(item.mood == "abandon" for item in bundle):
                self._abandon_count += 1
                self._abandon_last_at = time.time()
            else:
                self._abandon_count = 0

    def _panic_level(self) -> int:
        with self._abandon_lock:
            return self._abandon_count

    def _push_line(
        self,
        bundle: Sequence[lines.YandereLine],
        *,
        tier: int,
        weight: int,
        situation: str = "",
        auto: bool = False,
        proactive: bool = False,
        join: bool = False,
        target_lanlan: str | None = None,
    ) -> tuple[bool, str]:
        line = bundle[0]
        self._note_delivery_mood(bundle)
        panic = self._panic_level()
        prompt = lines.delivery_prompt(
            line,
            tier=tier,
            weight=weight,
            situation=situation,
            include_translation=bool(self._cfg.get("include_translation", True)),
            auto=auto,
            extra=tuple(bundle[1:]),
            panic=panic,
        )
        if proactive:
            event_type = "proactive_yandere"
        elif auto:
            event_type = "auto_yandere"
        else:
            event_type = "yandere"
        # "read" delivers the line into the host's next turn without starting
        # one, so a proactive line rides along with N.E.K.O's own proactive
        # chat instead of opening a second dialogue round.
        behavior = "read" if join else "respond"
        self._record_delivery(bundle)
        result = self.push_message(
            visibility=[],
            ai_behavior=behavior,
            parts=[{"type": "text", "text": prompt}],
            source="neko_yandere",
            priority=5 if proactive else (4 if auto else 7),
            target_lanlan=target_lanlan or None,
            metadata={
                "event_type": event_type,
                "delivery": behavior,
                "line_id": line.id,
                "language": line.lang,
                "tier": line.tier,
                "mood": line.mood,
                "weight": weight,
            },
        )
        submitted, reason = _submitted(result)
        if not submitted:
            self.logger.warning("[neko_yandere] push rejected: {}", reason or "unknown")
        return submitted, reason

    # ------------------------------------------------------------------
    # Control panel (hosted UI)
    # ------------------------------------------------------------------

    @ui.context(id="yandere_panel", title="病娇档位")
    async def yandere_panel_context(self):
        """Provide ``props.state`` for ``ui/panel.tsx``.

        Pure read: the panel preview must not spend the selector's no-repeat
        history, so it uses ``lines.sample_lines`` instead of ``select``.
        """

        tier = self._tier()
        weights = self._tier_weights()
        weight = weights[tier]
        configured = str(self._cfg.get("default_language", "zh"))
        if configured == "mix":
            samples = [lines.as_payload(item) for item in lines.sample_mixed(tier, weight, limit=3)]
            language = "mix"
        else:
            language = configured if configured in lines.LANGUAGES else "zh"
            samples = [
                lines.as_payload(item, include_translation=True)
                for item in lines.sample_lines(tier, weight, language=language, limit=5)
            ]
        library = lines.counts()
        tiers = [
            {
                "level": level,
                "name": lines.TIER_LABELS[level],
                "hint": lines.TIER_HINTS[level],
                "weight": weights[level],
                "active": level == tier,
            }
            for level in lines.TIERS
        ]
        return {
            "tier": tier,
            "min_tier": 1,
            "max_tier": 5,
            "tier_name": lines.TIER_LABELS[tier],
            "tier_hint": lines.TIER_HINTS[tier],
            "tiers": tiers,
            "weight": weight,
            "weight_band": lines.weight_band_label(weight),
            "min_weight": 0,
            "max_weight": 100,
            "language": language,
            "default_language": configured,
            "languages": list(lines.language_options()),
            "line_count": int(self._cfg.get("line_count", 1)),
            "min_count": 1,
            "max_count": 10,
            "sample": samples[0] if samples else None,
            "samples": samples,
            "library_total": library["total"],
            "by_language": library["by_language"],
            "by_tier": library["by_tier"],
            "auto_yandere": bool(self._cfg.get("auto_yandere", False)),
            "auto_mood": str(self._cfg.get("auto_mood", "auto")),
            "paused": self._paused(),
            "pause_remaining_minutes": self._pause_remaining_minutes(),
            "pause_minutes": int(self._cfg.get("pause_minutes", 30)),
        }

    # ------------------------------------------------------------------
    # LLM tool
    # ------------------------------------------------------------------

    @llm_tool(
        name="neko_yandere",
        description=TOOL_DESCRIPTION,
        parameters=YANDERE_SCHEMA,
        timeout=10.0,
    )
    async def neko_yandere_tool(
        self,
        *,
        language: Any = "auto",
        mood: Any = "auto",
        tier: Any = None,
        weight: Any = None,
        situation: Any = "",
        count: Any = None,
        **_: Any,
    ):
        try:
            level = lines.clamp_tier(
                tier if tier is not None else self._tier(), self._tier()
            )
            value = lines.clamp_weight(
                weight if weight is not None else self._tier_weight(level),
                self._tier_weight(level),
            )
            bundle = self._pick_bundle(
                language=language,
                mood=mood,
                tier=level,
                weight=value,
                situation=situation,
                count=count,
            )
        except Exception as exc:  # never leak a raw exception into the conversation
            self.logger.exception("[neko_yandere] selection failed")
            return _tool_error(
                "SELECTION_FAILED", f"台词选择失败（{type(exc).__name__}），稍后再试。"
            )
        self._last_line_id = bundle[0].id
        self._note_delivery_mood(bundle)
        return self._payload(
            bundle, tier=level, weight=value, situation=str(situation or "")
        )

    # ------------------------------------------------------------------
    # Entries: generation and delivery
    # ------------------------------------------------------------------

    @plugin_entry(
        id="yandere_now",
        name="现在病娇一句",
        description=NOW_DESCRIPTION,
        input_schema=YANDERE_SCHEMA,
        llm_result_fields=["summary", "line", "instruction"],
        metadata={"result_kind": "event", "expires_in_s": 60},
    )
    async def yandere_now_entry(
        self,
        *,
        language: Any = "auto",
        mood: Any = "auto",
        tier: Any = None,
        weight: Any = None,
        situation: Any = "",
        count: Any = None,
        **_,
    ):
        try:
            level = lines.clamp_tier(
                tier if tier is not None else self._tier(), self._tier()
            )
            value = lines.clamp_weight(
                weight if weight is not None else self._tier_weight(level),
                self._tier_weight(level),
            )
            bundle = self._pick_bundle(
                language=language,
                mood=mood,
                tier=level,
                weight=value,
                situation=situation,
                count=count,
            )
        except Exception as exc:
            self.logger.exception("[neko_yandere] yandere_now selection failed")
            return Err(SdkError(f"台词选择失败（{type(exc).__name__}）"))
        self._last_line_id = bundle[0].id
        self._note_delivery_mood(bundle)
        data = self._payload(
            bundle, tier=level, weight=value, situation=str(situation or "")
        )
        data["summary"] = data["summary"].replace(
            "请用", "请用病娇猫娘的语气，用", 1
        )
        return Ok(data)

    @ui.action(
        id="yandere_speak",
        label=tr("actions.yandere_speak.label", default="让猫娘病娇一句"),
        icon="message-circle",
        tone="primary",
        order=10,
    )
    @plugin_entry(
        id="yandere_speak",
        name="让猫娘主动病娇一句",
        description=SPEAK_DESCRIPTION,
        input_schema=YANDERE_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_speak_entry(
        self,
        *,
        language: Any = "auto",
        mood: Any = "auto",
        tier: Any = None,
        weight: Any = None,
        situation: Any = "",
        count: Any = None,
        **kwargs: Any,
    ):
        if self._paused():
            return Ok({
                "summary": (
                    "现在是「停一停」时间，这次没有出声。"
                    f"还剩大约 {self._pause_remaining_minutes()} 分钟。"
                ),
                "sent": False,
                "reason": "paused",
                "pause_remaining_minutes": self._pause_remaining_minutes(),
            })
        try:
            level = lines.clamp_tier(
                tier if tier is not None else self._tier(), self._tier()
            )
            value = lines.clamp_weight(
                weight if weight is not None else self._tier_weight(level),
                self._tier_weight(level),
            )
            bundle = self._pick_bundle(
                language=language,
                mood=mood,
                tier=level,
                weight=value,
                situation=situation,
                count=count,
            )
        except Exception as exc:
            self.logger.exception("[neko_yandere] yandere_speak selection failed")
            return Err(SdkError(f"台词选择失败（{type(exc).__name__}）"))
        line = bundle[0]
        self._last_line_id = line.id
        submitted, reason = self._push_line(
            bundle,
            tier=level,
            weight=value,
            situation=str(situation or ""),
            target_lanlan=_lanlan_from_kwargs(kwargs),
        )
        if not submitted:
            return Err(SdkError(f"病娇台词没有送出去（{reason or 'transport unavailable'}）"))
        payload: Dict[str, Any] = {
            "summary": f"已经让猫娘用{lines.LANGUAGE_NAMES[line.lang]}病娇了一句：『{line.text}』。",
            "line": line.text,
            "language": line.lang,
            "tier": level,
            "tier_name": lines.TIER_LABELS.get(level, ""),
            "mood": line.mood,
            "weight": value,
            "line_id": line.id,
            "submitted": True,
        }
        if len(bundle) > 1:
            payload["languages"] = [item.lang for item in bundle]
            payload["lines"] = [item.text for item in bundle]
        return Ok(payload)

    @plugin_entry(
        id="yandere_proactive",
        name="主动搭话式病娇",
        description=PROACTIVE_DESCRIPTION,
        input_schema=YANDERE_SCHEMA,
        llm_result_fields=["summary", "line"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_proactive_entry(
        self,
        *,
        language: Any = "auto",
        mood: Any = "auto",
        tier: Any = None,
        weight: Any = None,
        situation: Any = "",
        count: Any = None,
        **kwargs: Any,
    ):
        if self._paused():
            return Ok({
                "summary": (
                    "现在是「停一停」时间，这次没有打扰主人。"
                    f"还剩大约 {self._pause_remaining_minutes()} 分钟。"
                ),
                "sent": False,
                "reason": "paused",
            })
        host_state = await self._read_host_proactive(force=True)
        if not host_state.available:
            return Ok({
                "summary": "读不到 N.E.K.O 的主动搭话设置，这次没有打扰主人。",
                "sent": False,
                "reason": "host_unavailable",
                "host_proactive": host_state.as_dict(),
            })
        if not host_state.enabled:
            return Ok({
                "summary": "N.E.K.O 的主动搭话开关是关闭的，这次没有打扰主人。",
                "sent": False,
                "reason": "host_proactive_off",
                "host_proactive": host_state.as_dict(),
            })
        try:
            level = lines.clamp_tier(
                tier if tier is not None else self._tier(), self._tier()
            )
            value = lines.clamp_weight(
                weight if weight is not None else self._tier_weight(level),
                self._tier_weight(level),
            )
            bundle = self._pick_bundle(
                language=language,
                mood=mood,
                tier=level,
                weight=value,
                situation=situation,
                count=count,
            )
        except Exception as exc:
            self.logger.exception("[neko_yandere] yandere_proactive selection failed")
            return Err(SdkError(f"台词选择失败（{type(exc).__name__}）"))
        line = bundle[0]
        self._last_line_id = line.id
        join = str(self._cfg.get("proactive_delivery", "join")) == "join"
        submitted, reason = self._push_line(
            bundle,
            tier=level,
            weight=value,
            situation=str(situation or "这是猫娘主动搭话时顺便说的一句。"),
            proactive=True,
            join=join,
            target_lanlan=_lanlan_from_kwargs(kwargs),
        )
        if not submitted:
            return Err(SdkError(f"主动病娇没有送出去（{reason or 'transport unavailable'}）"))
        delivery = "join" if join else "separate"
        summary = (
            f"已经把一句{lines.LANGUAGE_NAMES[line.lang]}的病娇台词交给猫娘，"
            + (
                "会在 N.E.K.O 下次主动搭话时自然说出来。"
                if join
                else "让她现在就单独说一句。"
            )
        )
        return Ok({
            "summary": summary,
            "line": line.text,
            "language": line.lang,
            "tier": level,
            "tier_name": lines.TIER_LABELS.get(level, ""),
            "mood": line.mood,
            "weight": value,
            "line_id": line.id,
            "sent": True,
            "delivery": delivery,
            "joined_host_turn": join,
            "host_proactive": host_state.as_dict(),
        })

    # ------------------------------------------------------------------
    # Entries: library / preview / status / mode
    # ------------------------------------------------------------------

    @ui.action(id="yandere_preview", label=tr("actions.yandere_preview.label", default="预览一句病娇"), icon="eye", order=20)
    @plugin_entry(
        id="yandere_preview",
        name="预览病娇台词",
        description=PREVIEW_DESCRIPTION,
        input_schema=YANDERE_SCHEMA,
        llm_result_fields=["summary", "line", "variants"],
        metadata={"result_kind": "event", "expires_in_s": 120},
    )
    async def yandere_preview_entry(
        self,
        *,
        language: Any = "auto",
        mood: Any = "auto",
        tier: Any = None,
        weight: Any = None,
        situation: Any = "",
        count: Any = None,
        **_,
    ):
        try:
            level = lines.clamp_tier(
                tier if tier is not None else self._tier(), self._tier()
            )
            value = lines.clamp_weight(
                weight if weight is not None else self._tier_weight(level),
                self._tier_weight(level),
            )
            line = self._pick_line(
                language=language,
                mood=mood,
                tier=level,
                weight=value,
                situation=situation,
            )
        except Exception as exc:
            return Err(SdkError(f"台词选择失败（{type(exc).__name__}）"))
        self._last_line_id = line.id
        variants: List[Dict[str, Any]] = []
        for other in lines.LINES:
            if other.id == line.id:
                continue
            if other.lang == line.lang and other.tier == line.tier and other.mood == line.mood:
                variants.append(lines.as_payload(other))
            if len(variants) >= 3:
                break
        data = self._payload([line], tier=level, weight=value, situation=str(situation or ""))
        data["variants"] = variants
        data["summary"] = (
            f"{line.tier} 档「{lines.TIER_LABELS.get(level, '')}」·"
            f"进度条 {value}%（{lines.weight_band_label(value)}）·"
            f"{lines.MOOD_LABELS.get(line.mood, line.mood)}：{line.text}"
        )
        return Ok(data)

    @ui.action(id="yandere_library", label=tr("actions.yandere_library.label", default="查看病娇语录库"), icon="book-open", order=30)
    @plugin_entry(
        id="yandere_library",
        name="查看病娇语录库",
        description=LIBRARY_DESCRIPTION,
        input_schema=LIBRARY_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 300},
    )
    async def yandere_library_entry(
        self,
        *,
        language: Any = "all",
        tier: Any = "all",
        mood: Any = "all",
        limit: Any = 4,
        **_,
    ):
        lang = str(language or "all").strip().lower()
        raw_tier = str(tier if tier is not None else "all").strip().lower()
        mood_value = str(mood or "all").strip().lower()
        try:
            count = max(1, min(12, int(limit)))
        except (TypeError, ValueError):
            count = 4
        parsed_tier: int | None = None
        if raw_tier not in {"", "all", "auto"}:
            try:
                parsed_tier = max(1, min(5, int(raw_tier)))
            except (TypeError, ValueError):
                parsed_tier = None
        data = lines.library_summary(
            language=None if lang in {"", "all"} else lang,
            tier=parsed_tier,
            mood=None if mood_value in {"", "all"} else mood_value,
            limit=count,
        )
        by_lang = data["by_language"]
        data["summary"] = (
            f"病娇语录库共 {data['total']} 句：中文 {by_lang.get('zh', 0)}、"
            f"日语 {by_lang.get('ja', 0)}、英语 {by_lang.get('en', 0)}；"
            f"五个档位各 60 句，每档都有黏人/吃醋/占有/盯梢/甜腻五种情绪。"
        )
        return Ok(data)

    @ui.action(id="yandere_status", label=tr("actions.yandere_status.label", default="刷新病娇状态"), icon="refresh", order=40)
    @plugin_entry(
        id="yandere_status",
        name="查询病娇插件状态",
        description=STATUS_DESCRIPTION,
        input_schema=STATUS_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 60},
    )
    async def yandere_status_entry(self, **_):
        with self._auto_lock:
            auto_count = self._auto_count
            auto_last_at = self._auto_last_at
        panic = self._panic_level()
        host_state = await self._read_host_proactive(force=True)
        effective_interval = self._effective_auto_interval_seconds(host_state)
        host_note = ""
        if self._cfg.get("follow_host_proactive", True):
            host_note = (
                "；跟随宿主主动搭话（已开启）"
                if host_state.available and host_state.enabled
                else "；跟随宿主主动搭话（当前关闭或不可用，自动模式不会触发）"
            )
        weights = self._tier_weights()
        paused_note = (
            f"，停一停中（还剩约 {self._pause_remaining_minutes()} 分钟）"
            if self._paused()
            else ""
        )
        panic_note = f"，被抛弃失控度 {panic}" if panic else ""
        data = {
            "summary": (
                f"病娇语录 {len(lines.LINES)} 句，当前档位 {self._tier()}"
                f"「{lines.TIER_LABELS.get(self._tier(), '')}」，"
                f"该档进度条 {weights[self._tier()]}%，"
                f"默认语言 {self._cfg['default_language']}，"
                f"定时模式 {'开启' if self._cfg['auto_yandere'] else '关闭'}"
                f"（本次已 {auto_count}/{self._cfg['auto_max_per_session']} 次）"
                f"{paused_note}{panic_note}{host_note}。"
            ),
            "config": dict(self._cfg),
            "tier": self._tier(),
            "tier_name": lines.TIER_LABELS.get(self._tier(), ""),
            "tier_weights": {str(key): value for key, value in weights.items()},
            "weight": weights[self._tier()],
            "weight_band": lines.weight_band_label(weights[self._tier()]),
            "proactive_delivery": str(self._cfg.get("proactive_delivery", "join")),
            "counts": lines.counts(),
            "auto_count": auto_count,
            "auto_last_at": auto_last_at,
            "abandon_count": panic,
            "abandon_last_at": self._abandon_last_at,
            "effective_auto_interval_seconds": effective_interval,
            "host_proactive": host_state.as_dict(),
            "paused": self._paused(),
            "pause_remaining_minutes": self._pause_remaining_minutes(),
            "started_at": self._started_at,
            "last_line_id": self._last_line_id,
            "last_delivery": dict(self._last_delivery),
            "recent_line_ids": list(self._selector.recent_ids),
        }
        return Ok(data)

    @ui.action(
        id="yandere_mode",
        label=tr("actions.yandere_mode.label", default="定时病娇开关"),
        icon="clock",
        tone="default",
        order=80,
    )
    @plugin_entry(
        id="yandere_mode",
        name="开关定时病娇模式",
        description=MODE_DESCRIPTION,
        input_schema=MODE_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_mode_entry(
        self,
        *,
        enabled: Any,
        interval_minutes: Any = None,
        **_,
    ):
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() in {"1", "true", "yes", "on", "开", "开启"}
        enabled = bool(enabled)
        interval: int | None
        if interval_minutes in (None, ""):
            interval = None
        else:
            try:
                interval = int(interval_minutes)
            except (TypeError, ValueError):
                interval = None

        update: Dict[str, Any] = {"auto_yandere": enabled}
        if interval is not None:
            update["auto_interval_minutes"] = max(0, min(180, interval))
        persisted = await self._persist(update)
        with self._auto_lock:
            self._auto_last_at = time.time()
            if not enabled:
                self._auto_count = 0

        minutes = int(self._cfg["auto_interval_minutes"])
        follow_host = bool(self._cfg.get("follow_host_proactive", True))
        if enabled and minutes == 0 and follow_host:
            interval_note = "，跟随 N.E.K.O 主动搭话间隔（最低 5 分钟）"
        elif enabled:
            interval_note = f"，间隔 {minutes} 分钟"
        else:
            interval_note = ""
        summary = (
            f"定时病娇模式已{'开启' if enabled else '关闭'}"
            + interval_note
            + ("（已写入配置）" if persisted else "（仅本次运行生效）")
        )
        return Ok({
            "summary": summary,
            "auto_yandere": enabled,
            "interval_minutes": minutes,
            "follow_host_proactive": follow_host,
            "persisted": persisted,
        })

    @plugin_entry(
        id="yandere_set_mood",
        name="设置定时病娇情绪",
        description=SET_MOOD_DESCRIPTION,
        input_schema=MOOD_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_set_mood_entry(self, *, mood: Any = None, **_):
        previous = str(self._cfg.get("auto_mood", "auto"))
        resolved = lines.normalize_mood(mood, previous)
        persisted = await self._persist({"auto_mood": resolved})
        name = "自动" if resolved == "auto" else lines.MOOD_LABELS.get(resolved, resolved)
        return Ok({
            "summary": (
                f"定时病娇情绪已设为 {name}"
                + ("（已写入配置）" if persisted else "（仅本次运行生效）")
            ),
            "mood": resolved,
            "mood_name": name,
            "previous_mood": previous,
            "persisted": persisted,
        })

    # ------------------------------------------------------------------
    # Entries: controls used by the panel
    # ------------------------------------------------------------------

    @ui.action(
        id="yandere_set_tier",
        label=tr("actions.yandere_set_tier.label", default="切换病娇档位"),
        icon="sliders",
        tone="primary",
        order=50,
    )
    @plugin_entry(
        id="yandere_set_tier",
        name="切换病娇档位",
        description=SET_TIER_DESCRIPTION,
        input_schema=TIER_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_set_tier_entry(self, *, tier: Any = None, **_):
        previous = self._tier()
        level = lines.clamp_tier(tier, previous)
        persisted = await self._persist({"default_tier": level})
        weights = self._tier_weights()
        weight = weights[level]
        sample = lines.sample_lines(level, weight, language=self._sample_language(), limit=1)
        summary = (
            f"当前档位已切到 {level}「{lines.TIER_LABELS.get(level, '')}」，"
            f"该档进度条 {weight}%（{lines.weight_band_label(weight)}）"
            + ("（已写入配置）" if persisted else "（仅本次运行生效）")
        )
        self.logger.info("[neko_yandere] tier {} -> {}", previous, level)
        return Ok({
            "summary": summary,
            "tier": level,
            "tier_name": lines.TIER_LABELS.get(level, ""),
            "weight": weight,
            "weight_band": lines.weight_band_label(weight),
            "previous_tier": previous,
            "persisted": persisted,
            "sample": lines.as_payload(sample[0]) if sample else None,
        })

    @ui.action(
        id="yandere_set_weight",
        label=tr("actions.yandere_set_weight.label", default="调整档位进度条"),
        icon="sliders",
        tone="default",
        order=55,
    )
    @plugin_entry(
        id="yandere_set_weight",
        name="调整档位进度条",
        description=SET_WEIGHT_DESCRIPTION,
        input_schema=WEIGHT_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_set_weight_entry(
        self,
        *,
        tier: Any = None,
        weight: Any = None,
        **_,
    ):
        level = lines.clamp_tier(tier if tier is not None else self._tier(), self._tier())
        previous = self._tier_weight(level)
        value = lines.clamp_weight(weight, previous)
        persisted = await self._persist({lines.tier_weight_key(level): value})
        weights = self._tier_weights()
        sample = lines.sample_lines(level, value, language=self._sample_language(), limit=1)
        summary = (
            f"档位 {level}「{lines.TIER_LABELS.get(level, '')}」的进度条已调到 "
            f"{value}%（{lines.weight_band_label(value)}）"
            + ("（已写入配置）" if persisted else "（仅本次运行生效）")
        )
        self.logger.info(
            "[neko_yandere] tier {} weight {} -> {}", level, previous, value
        )
        return Ok({
            "summary": summary,
            "tier": level,
            "tier_name": lines.TIER_LABELS.get(level, ""),
            "weight": value,
            "weight_band": lines.weight_band_label(value),
            "previous_weight": previous,
            "tier_weights": {str(key): item for key, item in weights.items()},
            "persisted": persisted,
            "sample": lines.as_payload(sample[0]) if sample else None,
        })

    @ui.action(
        id="yandere_set_language",
        label=tr("actions.yandere_set_language.label", default="选择台词语言"),
        icon="languages",
        tone="default",
        order=60,
    )
    @plugin_entry(
        id="yandere_set_language",
        name="选择台词语言",
        description=SET_LANGUAGE_DESCRIPTION,
        input_schema=LANGUAGE_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_set_language_entry(self, *, language: Any = None, **_):
        previous = str(self._cfg.get("default_language", "zh"))
        resolved = lines.normalize_language(language, previous)
        if resolved not in (*lines.LANGUAGES, "mix"):
            resolved = "zh"
        persisted = await self._persist({"default_language": resolved})
        name = "混合语言" if resolved == "mix" else lines.LANGUAGE_NAMES.get(resolved, resolved)
        preview_language = resolved if resolved in lines.LANGUAGES else "zh"
        tier = self._tier()
        sample = lines.sample_lines(
            tier, self._tier_weight(tier), language=preview_language, limit=1
        )
        summary = (
            f"台词语言已设为 {name}"
            + ("（已写入配置）" if persisted else "（仅本次运行生效）")
        )
        self.logger.info("[neko_yandere] language {} -> {}", previous, resolved)
        return Ok({
            "summary": summary,
            "language": resolved,
            "language_name": name,
            "previous_language": previous,
            "persisted": persisted,
            "sample": lines.as_payload(sample[0]) if sample else None,
        })

    @ui.action(
        id="yandere_set_count",
        label=tr("actions.yandere_set_count.label", default="设置每次说几句"),
        icon="hash",
        tone="default",
        order=70,
    )
    @plugin_entry(
        id="yandere_set_count",
        name="设置每次说几句",
        description=SET_COUNT_DESCRIPTION,
        input_schema=COUNT_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_set_count_entry(self, *, count: Any = None, **_):
        previous = int(self._cfg.get("line_count", 1))
        resolved = lines.clamp_count(count, previous)
        persisted = await self._persist({"line_count": resolved})
        summary = (
            f"每次病娇已设为 {resolved} 句"
            + ("（已写入配置）" if persisted else "（仅本次运行生效）")
        )
        return Ok({
            "summary": summary,
            "count": resolved,
            "previous_count": previous,
            "persisted": persisted,
        })

    @ui.action(
        id="yandere_stop",
        label=tr("actions.yandere_stop.label", default="停一停（暂停）"),
        icon="shield",
        tone="danger",
        order=90,
    )
    @plugin_entry(
        id="yandere_stop",
        name="停一停",
        description=STOP_DESCRIPTION,
        input_schema=STOP_SCHEMA,
        llm_result_fields=["summary"],
        metadata={"result_kind": "event", "expires_in_s": 30},
    )
    async def yandere_stop_entry(self, *, minutes: Any = None, **_):
        if minutes in (None, ""):
            minutes_value = int(self._cfg.get("pause_minutes", 30))
        else:
            try:
                minutes_value = int(minutes)
            except (TypeError, ValueError):
                minutes_value = int(self._cfg.get("pause_minutes", 30))
        if minutes_value <= 0:
            self._paused_until = 0.0
            summary = "已解除「停一停」，猫娘可以继续病娇了……如果想继续安静，随时再点一次。"
            return Ok({
                "summary": summary,
                "paused": False,
                "pause_remaining_minutes": 0,
            })
        minutes_value = max(1, min(720, minutes_value))
        self._paused_until = time.time() + minutes_value * 60
        await self._persist({"auto_yandere": False})
        with self._auto_lock:
            self._auto_count = 0
        summary = (
            f"已让猫娘安静下来：接下来 {minutes_value} 分钟不会主动病娇，"
            "定时模式也关掉了。主人说停就停。"
        )
        self.logger.info("[neko_yandere] paused for {} minutes", minutes_value)
        return Ok({
            "summary": summary,
            "paused": True,
            "pause_remaining_minutes": minutes_value,
            "auto_yandere": False,
        })

    # ------------------------------------------------------------------
    # Opt-in timer
    # ------------------------------------------------------------------

    @timer_interval(
        id="auto_yandere_tick",
        seconds=60,
        name="定时病娇检查",
        auto_start=True,
    )
    async def auto_yandere_tick(self, **_):
        if not self._cfg.get("auto_yandere"):
            return Ok({"skipped": "disabled"})
        if self._paused():
            return Ok({"skipped": "paused"})
        if lines.in_quiet_hours(datetime.now(), str(self._cfg.get("quiet_hours", ""))):
            return Ok({"skipped": "quiet_hours"})

        host_state: host_proactive.HostProactiveState | None = None
        if self._cfg.get("follow_host_proactive", True):
            host_state = await self._read_host_proactive()
            if not host_state.available:
                return Ok({"skipped": "host_unavailable"})
            if not host_state.enabled:
                return Ok({"skipped": "host_proactive_off"})

        now = time.time()
        interval_seconds = self._effective_auto_interval_seconds(host_state)
        max_per_session = max(1, int(self._cfg.get("auto_max_per_session", 6)))

        with self._auto_lock:
            if self._auto_count >= max_per_session:
                return Ok({"skipped": "session_cap"})
            if now - self._auto_last_at < interval_seconds:
                return Ok({"skipped": "interval"})
            # Reserve this slot before the (synchronous) push so two ticks
            # cannot both pass the checks.
            self._auto_last_at = now

        mood = self._cfg.get("auto_mood", "auto")
        bundle = self._pick_bundle(
            language="auto",
            mood=mood,
            situation="这是定时病娇：主人已经有一阵子没动静了，她开始害怕被冷落、被抛下。",
        )
        line = bundle[0]
        tier = line.tier
        weight = self._tier_weight(tier)
        submitted, reason = self._push_line(
            bundle,
            tier=tier,
            weight=weight,
            auto=True,
            join=str(self._cfg.get("proactive_delivery", "join")) == "join",
        )
        if not submitted:
            with self._auto_lock:
                self._auto_last_at = 0.0
            return Ok({"sent": False, "reason": reason, "line_id": line.id})

        with self._auto_lock:
            self._auto_count += 1
            count = self._auto_count
        self._last_line_id = line.id
        self.logger.info("[neko_yandere] auto yandere sent ({}), line={}", count, line.id)
        return Ok({
            "sent": True,
            "line_id": line.id,
            "auto_count": count,
            "follow_host_proactive": bool(self._cfg.get("follow_host_proactive", True)),
            "host_proactive": host_state.as_dict() if host_state is not None else None,
        })

    def _sample_language(self) -> str:
        configured = str(self._cfg.get("default_language", "zh"))
        if configured == "mix":
            return "zh"
        return configured if configured in lines.LANGUAGES else "zh"
