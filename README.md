# 猫娘病娇插件（N.E.K.O. Plugin）

> 让 N.E.K.O 的猫娘变成一只**只看着你的病娇**：五个档位气质差别非常明显，从甜软撒娇、
> 酸溜溜吃醋、温柔的命令式占有、低气压黑化，一路到 **MAX 病态美**；
> 每个档位都有自己的一条 0-100 进度条，可以在该档位内部继续加重。

- 插件 id：`neko_yandere`
- 版本：`1.1.0`
- 类型：普通插件（Python 独立进程），入口 `plugin.plugins.neko_yandere:NekoYanderePlugin`
- 依赖：无第三方包（Python 标准库 + N.E.K.O SDK）
- 语言：中文 / 日语 / 英语 台词库，界面上提供中文、English、日本語、한국어 四语言文案
- 内容：300 句手写台词（3 语言 × 5 档位 × 5 情绪 × 4 个力度点）

## 特性

- **五个档位，气质差别一眼可辨**：
  1 轻度·撒娇（几乎就是普通黏人猫娘）→ 2 中度·吃醋（酸、赌气、追问）→
  3 重度·占有（温柔的命令式：看着我/只准想我/哪里都不许去）→
  4 极限·黑化（笑容变淡、精确数着你的一切、细思极恐）→
  **5 MAX·病娇全开（病态美：永远的誓言、名字/呼吸/梦写成诗，毛骨悚然却让人移不开眼）**。
  台词库用「档位签名词」强制区分档位，低档不会串到高档的语气，MAX 也不会退回软萌。
  选中一个档位后，下面每一条滑杆都只调节**它自己那个档位**的 0-100 力度；
  每条台词带一个 `heat`（档位内的轻重值），滑杆会挑最接近的台词，所以同一个档位可以从
  「该档最轻」一路拉到「这一档的极限」，提示词也会把该档的表演方式（语速/停顿/气声/誓言感）
  一并交给对话模型。
- **五种情绪**：黏人（clingy）、吃醋（jealous）、占有（possessive）、盯梢（watch）、甜腻（sweet）。
- **三种语言**：中文 `zh`、日语 `ja`、英语 `en`；也可以选 `mix` 每句换一种语言。
- **对话中可用**：`neko_yandere` 是对话期间的 LLM 工具，模型可以把台词原样说出来；
  `yandere_now` 是给 Agent 路由的入口。
- **主动开口**：`yandere_speak` 让猫娘单独说一句；`yandere_proactive` 跟随 N.E.K.O 自己的
  「主动搭话」开关，默认融进宿主那轮搭话，不额外多开一轮。
- **定时病娇（默认关闭）**：开启后按间隔主动病娇，跟随宿主「主动搭话」、最短 5 分钟、
  有次数上限和免打扰时段；只在用户明确开启后才运行。
- **Hosted UI 控制面板**：五个档位按钮 + **每个档位一条 0-100 滑杆** + 示例台词预览 +
  语言 / 句数 / 定时开关 + 「停一停」安全刹车。
- **安全刹车**：`yandere_stop` 会立刻关掉定时模式并让插件安静一段时间（默认 30 分钟，可解除）。

## 安装

### 从插件中心安装（推荐）

1. 打开 N.E.K.O → 插件中心。
2. 搜索「猫娘病娇」或插件 id `neko_yandere`。
3. 点击安装，安装完成后在插件详情里点「启动」，打开「病娇档位」面板即可调整。

### 本地开发安装

在 N.E.K.O 源码树中把插件目录放到 `plugin/plugins/neko_yandere/`，然后在插件中心启用；
或者使用插件中心的开发模式注册本地目录（目录名必须等于插件 id `neko_yandere`）：

```text
<插件目录>/
├── plugin.toml
├── __init__.py
├── lines.py
├── host_proactive.py
├── config.example.toml
├── config.schema.json
├── i18n/{zh-CN,en,ja,ko}.json
├── ui/panel.tsx
├── docs/guide.md
├── profiles/default.toml
├── content/tier{1..5}.json
└── tests/
```

## 使用

### 控制面板

插件中心 → 猫娘病娇插件 → 「病娇档位」面板：

| 控件 | 作用 |
|---|---|
| 档位按钮（5 个） | 切换当前档位。切换只换内容档位，不会解锁任何越界内容。 |
| 每个档位下的进度条（5 条） | 调节**该档位自己**的 0-100 力度：0 = 该档最轻，100 = 该档内拉满。 |
| 示例台词卡 | 预览当前档位 + 力度会说成什么样，「换一句看看」轮换示例。 |
| 台词语言 | 中文 / 日语 / 英语 / 混合。 |
| 每次说几句 | 1-10 句；定时模式与手动点播都按这个数量。 |
| 定时病娇 | 默认关闭；开启后跟随宿主「主动搭话」。 |
| 停一停 | 关掉定时模式并暂停主动开口（默认 30 分钟），暂停中显示「解除暂停」。 |

### 入口（Agent / 插件中心 / 其它插件可调用）

| 入口 | 作用 |
|---|---|
| `neko_yandere`（LLM 工具） | 对话中取一句病娇台词交给模型说出来 |
| `yandere_now` | 取一句台词材料（不推送） |
| `yandere_speak` | 主动推送一句（单独起一轮） |
| `yandere_proactive` | 跟随宿主「主动搭话」说一句 |
| `yandere_preview` | 预览当前档位/力度的示例 |
| `yandere_library` | 查看语录库统计与示例 |
| `yandere_status` | 查询当前档位、五条进度条、定时状态、暂停状态 |
| `yandere_mode` | 开关定时病娇模式并调整间隔 |
| `yandere_set_mood` | 设置定时模式偏好的情绪 |
| `yandere_set_tier` | 切换档位 |
| `yandere_set_weight` | 调整某个档位的 0-100 进度条 |
| `yandere_set_language` | 选择台词语言 |
| `yandere_set_count` | 设置每次说几句 |
| `yandere_stop` | 停一停（安全刹车） |

## 配置

运行期配置在 `<N.E.K.O 用户数据>/plugins/neko_yandere/config/plugin.toml`，也可以在插件中心
「配置」里改。完整模板见 `config.example.toml`，`config.schema.json` 提供配置表单。

| key | 默认 | 说明 |
|---|---|---|
| `default_tier` | `2` | 当前档位 1-5 |
| `tier1_weight` … `tier5_weight` | `40/50/60/70/80` | 每个档位自己的 0-100 进度条 |
| `default_language` | `"zh"` | `zh` / `ja` / `en` / `mix` |
| `line_count` | `1` | 一次说几句（1-10） |
| `auto_yandere` | `false` | 定时病娇，默认关闭 |
| `auto_interval_minutes` | `0` | 0 = 跟随宿主主动搭话间隔（最低 5 分钟）；5-180 = 固定间隔 |
| `auto_max_per_session` | `6` | 每次启动最多自动开口几次 |
| `auto_mood` | `"auto"` | 定时模式偏好的情绪 |
| `follow_host_proactive` | `true` | 跟随宿主「主动搭话」开关 |
| `proactive_delivery` | `"join"` | `join` 融进宿主那轮；`separate` 立刻单独说 |
| `quiet_hours` | `"23:00-08:00"` | 免打扰时段，支持跨午夜，留空 = 不限制 |
| `pause_minutes` | `30` | 「停一停」默认暂停分钟数（1-720） |
| `include_translation` | `true` | 交给模型时是否附带中文释义 |

## 安全边界

- 所有档位都只是**安全的猫娘角色扮演**：没有暴力、伤害、自残、死亡、监禁、威胁、诅咒、
  性暗示、脏话或侮辱，也不会要求你疏远现实中的家人朋友、不吃饭或不睡觉。
- 「盯梢」类台词的「我一直看着你」只是角色扮演式的关注，**不声称**任何真实的监控 / 定位 /
  查看设备的能力。
- 台词最后一道提示词里固定携带安全边界；猫娘不会真的越界。
- 说停就停：`yandere_stop` 会关掉定时模式并静音一段时间；对话里说「停」「不想听」也会立刻收住。
- 定时模式默认关闭，只在用户明确开启后运行，并受宿主主动搭话开关、间隔、次数上限、免打扰约束。

## 开发与测试

```powershell
cd <插件目录>

# 单元测试（纯 stdlib；需要把 N.E.K.O 的 SDK stub 放到 PYTHONPATH，或在宿主源码树里跑）
$env:PYTHONPATH = "<N.E.K.O 源码根>/plugin/.."   # 或使用本地 stub 目录
uv run --no-project --python 3.11 --with pytest python -m pytest -q

# lint（CI 使用 ruff）
uv run --no-project --python 3.11 --with ruff ruff check .

# 官方检查 / 打包（在 N.E.K.O 源码根目录用 uv）
uv run neko-plugin check neko_yandere
uv run neko-plugin check -r --market-release neko_yandere
uv run neko-plugin build neko_yandere
```

台词库源文件在 `content/tier{1..5}.json`，修改后运行 `python tools/build_bank.py` 重新生成
`lines.py` 里的 `LINES` 数据块（生成时会校验 3×5×4 网格、id 规则和安全词表）。

## 版本

- `1.1.0` — 档位重做：五个档位「气质」差别明显（甜软 → 酸 → 命令式占有 → 低气压黑化 →
  病态美 MAX），台词库按档位签名词重写；提示词加入逐档表演方式（语速/停顿/气声/誓言感）；
  面板与四语言档位说明同步更新。仍是安全角色扮演。
- `1.0.1` — 显式声明 SDK 能力（`plugin_sdk.main_agent.messages:push` 与 loopback
  `system.network:connect`），消除市场权限扫描警告；功能与 1.0.0 相同。
- `1.0.0` — 首个版本：五档位 + 每档独立进度条、300 句三语台词库、LLM 工具与 13 个入口、
  Hosted UI 面板、定时病娇（默认关闭）、停一停安全刹车。

## 许可

MIT，见 `LICENSE`。
