# 猫娘病娇插件 — 设计说明

版本 1.0.0 · 插件 id `neko_yandere`

本文件记录实现取舍，方便以后维护。用户文档见 `README.md` 与 `docs/guide.md`。

## 1. 目标与边界

插件只做一件事：把**安全、手写、可调轻重**的病娇猫娘台词交给宿主，让猫娘用角色口吻说出来。

- 不访问外部网络（唯一的网络调用是只读 loopback 的宿主主动搭话状态查询）。
- 不读聊天记录、屏幕、剪贴板、文件。
- 不持久化对话内容，只持久化用户配置。
- 所有台词都是安全的角色扮演玩闹：没有暴力、伤害、自残、死亡、监禁、威胁、诅咒、
  性暗示、脏话或侮辱；不声称真实监控能力；不诱导危险/不健康行为。固定边界块
  `lines.YANDERE_RULES` 永远随提示词一起进入模型。

## 2. 二维强度模型（本插件的核心）

| 维度 | 取值 | 作用 |
|---|---|---|
| 档位 `tier` | 1 轻度·撒娇 / 2 中度·吃醋 / 3 重度·占有 / 4 极限·黑化 / 5 MAX·病娇全开 | 决定**内容档位与气质**（甜 → 酸 → 命令占有 → 低气压 → 病态美） |
| 档位内力度 `weight` | 每个档位各自 0-100 | 只在该档位内部微调轻重，不会越到下一档 |
| 台词力度 `heat` | 每句台词 15 / 40 / 65 / 90 | 台词在该档位内的轻重刻度 |

选择器把 0-100 的滑杆映射到 `target = 15 + weight * 0.75`（即 15-90），选出离 target 最近的
heat 段的台词；同一 heat 段内随机、并避开最近用过的 id。滑杆 0 / 25 / 50 / 75 / 100
分别落到 15 / 40 / 50-65 边界 / 65-90 边界 / 90。这样"每个档位一条进度条"是真实生效的，
不是装饰。

**档位差异是硬约束，不是形容词**：每个档位有自己的一组「档位签名词」，`tests/test_lines.py`
会强制「每条台词必须命中本档签名词」，并且「低档台词不许出现更高档的独占词」——
例如 tier1 不能出现吃醋/命令词，tier2 不能出现「只准/永远」，tier4 不能出现「永远/世界只剩」，
tier5 的 heat90 必须全部命中最高档签名词。这样切档位时听众能立刻分辨出气质变化。

配置里每个档位各有一个持久化 key（`tier1_weight` … `tier5_weight`），面板上五条滑杆互不影响。

## 3. 台词库

- 总数 360 = 3 语言 × 5 档位 × 6 情绪 × 4 个 heat 点。
- 情绪：`clingy` 黏人 / `jealous` 吃醋 / `possessive` 占有 / `watch` 盯梢 / `sweet` 甜腻 /
  `abandon` 被抛弃（你要离开/冷落她时的挽留与失控边缘；每档 12 句）。
- 语言：`zh` 中文（默认）/ `ja` 日语 / `en` 英语。
- 每条记录：`id`（命名 `y<lang>-t<tier>-<mood>-<heat>`；v1.1.0 是档位内容重做，同一槽位
  沿用原 id，此后单条台词再修改才新增 id 后缀）、`lang`、`tier`、`mood`、
  `heat`、`text`、`meaning`（ja/en 的中文释义）、`tone`。
- 源文件是 `content/tier{1..5}.json`；`tools/build_bank.py` 校验网格、id、长度和安全词表后，
  重新生成 `lines.py` 里的 `LINES` 数据块。不要在 `lines.py` 里手工改台词。
- 档位气质的词表契约（中文示例）：
  - tier2 吃醋：刚才/谁/手机/别人/委屈/赌气……
  - tier3 命令占有：只准/不许/看着我/哪里都/跑掉……
  - tier4 黑化：数/影子/镜子/练习/睡着/耳边/记下来……
  - tier5 病态美：永远/一直一直/全部/唯一/只能/世界只剩/藏/刻/名字/梦/誓言/呼吸……
  完整的中/日/英三套签名词与独占词在 `tests/test_lines.py` 的 `TIER_SIGNATURES` /
  `TIER_EXCLUSIVE` 里。

## 4. 提示词与投递

`lines.delivery_prompt()` 把以下内容交给对话模型：

- 原样台词（含中文释义、语气提示）；
- 当前档位和档位内力度说明；
- **该档位的表演方式**（`TIER_PERFORMANCE`）：tier1 轻快甜软、tier2 酸且尾音下沉、
  tier3 语速放慢句尾加重、tier4 笑意变淡声音放轻并在关键词后停顿、
  tier5 像念誓言一样平静缓慢、关键词轻到像耳语、停顿比说话更有压迫感；
- **被抛弃专用指令**（`lines.abandon_clause()`）：当台词属于 `abandon` 情绪时追加"她最害怕的
  场景"提示——句子断裂、重复你的名字/"不要走"、呼吸变乱、笑着恳求；失控度越高，提示里越强调
  急促、重复和停住说不出话；同时明确只允许挽留和等待，禁止威胁/自伤/真实控制；
- 固定的安全边界块（明确「允许病态审美、禁止伤害」）；
- 可选的情境补充。

投递方式（`push_message`）：

- `yandere_speak`：`ai_behavior="respond"`，单独起一轮说；
- `yandere_proactive` / 定时模式：默认 `join` → `ai_behavior="read"`，融入宿主下一轮主动搭话，
  不额外多开一轮；`separate` → `respond`；
- 所有投递 `visibility=[]`，台词由模型说出来，而不是直接显示成用户消息。

## 5. 宿主主动搭话集成

`host_proactive.py` 只向 `http://127.0.0.1:48911/api/proactive/mode` 发只读 GET，带 30 秒缓存；
非 loopback 地址一律拒绝。自动模式开启时：

1. 定时器每 60 秒检查一次；
2. 定时模式关闭 / 暂停中 / 免打扰时段 → 跳过；
3. 跟随宿主时，宿主主动搭话关闭或不可用 → 跳过；
4. 间隔未到 / 本次会话次数已满 → 跳过；
5. 通过后挑选台词并投递。

自动模式默认关闭，间隔最低 5 分钟，次数默认 6 次/会话，且受免打扰时段约束。

## 6. 配置与状态

- 业务配置表是 `[yandere]`（**不是** `[neko_yandere]`，与插件 id 同名的顶层表会被分发配置逻辑接管）。
- 读写走 `self.config.dump()` / `self.config.update({"yandere": {...}})`；`lines.normalize_config()`
  负责所有范围 clamp 和枚举兜底。
- 面板写入后 5 秒内的 `config_change` 会跳过重载，避免宿主返回旧 dump 把刚写入的值覆盖掉。
- 「停一停」的暂停截止时间 `_paused_until` 只在内存中（重启即解除）；定时模式开关本身会持久化。

## 7. Hosted UI 数据流

`[[plugin.ui.panel]]` → `ui/panel.tsx`，`context = "yandere_panel"` 对应
`@ui.context(id="yandere_panel")`。面板只读 `props.state`、只调用 `@ui.action` 暴露的入口：

`yandere_set_tier` / `yandere_set_weight` / `yandere_set_language` / `yandere_set_count` /
`yandere_mode` / `yandere_stop`（另有 speak / preview / library / status 供插件中心使用）。

五个档位各渲染一条 `Slider`（0-100），拖动时本地草稿即时反馈、350 ms 防抖后写回，
失败回滚并 toast；任何 action 成功后 `props.api.refresh()` 重新拉取 context。

## 8. 安全设计

- 固定边界块不可配置、不可删除，始终进入提示词；边界块明确「允许病态的审美和执着表达
  （过度记忆、精确计数、忽然安静、诗意意象），但禁止伤害」——这是「病态美」与「越界」的分界线；
- 最高档位也只是一场没有伤害的病态表演：没有暴力、威胁、监禁、真实监控或社交隔离；
- 「盯梢」类台词只写角色扮演级别的「我一直看着你」，不声称真实监控/定位；
- 定时模式默认关闭、opt-in、最短 5 分钟、次数上限、免打扰、跟随宿主主动搭话；
- 停一停（`yandere_stop`）立即关闭定时模式并静音，配置可调 1-720 分钟；
- 面板与指南都明确写出安全边界与「说停就停」。

## 9. 测试与打包

- `tests/test_lines.py`：300 句网格完整性、id 唯一、长度、禁用词/安全词、选择器、进度条映射、
  配置 clamp、免打扰、提示词边界。
- `tests/test_manifest_contract.py`：manifest 市场规则、入口/工具/面板契约、i18n key 一致、
  config.schema 与 `[yandere]` key 一致、TSX 宿主限制、无外部依赖。
- `tests/test_host_proactive.py`：loopback 校验、缓存、payload 解析。
- CI：`.github/workflows/verify.yml` 调官方 reusable workflow；发布走 `release.yml`（受管模板，
  不要手改）。
- 构建：`uv run neko-plugin build neko_yandere` 产出 `<id>.neko-plugin`；没有 `include`
  allow-list，`ui/`、`i18n/`、`docs/`、`content/` 都会随目录进包。

## 10. 权限声明

`plugin.toml` 的 `[permissions.require]` 显式声明了插件实际使用的两项 SDK 能力：

- `plugin_sdk.main_agent.messages:push`：通过 `self.push_message()` 把台词交给猫娘
  （普通、主动搭话、定时三种投递方式）。
- `system.network:connect`：`host_proactive.py` 对宿主自己的
  `http://127.0.0.1:48911/api/proactive/mode` 做只读 loopback GET；`hosts` 只写这一条
  loopback 地址，没有外部网络访问。

两项都写 `reason`（中/英），`require` 不带 `background`。权限声明目前只用于
`neko-plugin check` / 安装前展示，宿主后续版本才会启用运行时确认。

## 11. 已知取舍
- 台词库是手写的固定文本，不调用模型生成，因此可离线、可审查、可复现。
- 面板预览是确定性的（同一档位 + 力度总返回同一组示例），且不消耗选择器的「不重复」历史。
- `mix` 语言在一次投递里优先覆盖不同语言，超过三种语言后循环。
- 暂停状态不持久化：重启插件后自动模式仍然关闭（持久化），但「停一停」计时会结束。

## 12. 被抛弃 / 失控度机制

- 新增 bandon（被抛弃）情绪：每档 12 句（3 语言 × 4 heat），全库 60 句。
- 触发：LLM 工具描述要求，当主人说「我要走了」「再见」「分手」「不要你了」「喜欢别人」
  或很久不理她时，优先传 mood=abandon；infer_mood() 也会从 situation 里的
  离开/冷落/没动静等关键词推断；定时模式在长时间无互动时会用「她开始害怕被冷落、
  被抛下」作为情境，因此更容易落到 abandon。
- 失控度：_abandon_count 记录连续 abandon 投递次数。每次 abandon 投递 +1，
  任何正常投递把它清零；lines.abandon_clause(panic) 会把「第 N 次被冷落」或
  「失控度很高」写进提示词，让语气更急、更重复、更破碎。状态入口会返回该计数。
- 安全性：abandon 专用提示块只允许挽留/等待/重复/诗意的失控，明确禁止威胁、自伤、
  「你走我就去死」式情感勒索、真实监控或囚禁；安全边界块始终随提示词下发。
