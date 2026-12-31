# 发布记录与流程

插件：**猫娘病娇插件**（id `neko_yandere`）
仓库：`https://github.com/mintpixiu/n.e.k.o_plugin_neko_yandere`
市场 id 规则：`^[a-z][a-z0-9_]*$`，已满足。

## 版本纪律

- `plugin.toml` 的 `version` 是唯一版本源；`pyproject.toml` 与 README 同步。
- **已发布过的版本号绝不复用**（stable / beta 都不行）。
- 发布 tag 形如 `v<version>`（如 `v1.0.0`），**必须打在最终提交上**，且 `main == tag`；
  已发布的 tag 不得移动或重打，否则 Release 资产与 `market-evidence.json` 会不一致。
- 发版后再有的文档修正，留到下一次发版一起带上，不要单独推 main 造成 tag 落后。
- 不提交：`.venv/`、`__pycache__/`、`.pytest_cache/`、`.ruff_cache/`、`_notes/`、任何 SDK stub、
  本机临时目录、密钥。

## 发布前检查（在 N.E.K.O 源码根目录执行）

```powershell
cd <N.E.K.O 源码根>
$env:UV_CACHE_DIR = "<本机 uv 缓存目录>"

uv run neko-plugin check neko_yandere
uv run neko-plugin check -r --market-release neko_yandere
```

要求：0 error、无 `[FAIL]`，warning 逐条确认。

本地可移植测试（不需要宿主）：

```powershell
cd <插件目录>
uv run --no-project --python 3.11 --with pytest python -m pytest -q
uv run --no-project --python 3.11 --with ruff==0.12.4 ruff check .
```

## 发布步骤（三步，缺一不可）

1. 提交并推送 main：

   ```powershell
   git push origin main
   ```

2. 打 annotated tag 并推送：

   ```powershell
   git tag -a v1.0.0 -F <tag-message-file>
   git push origin v1.0.0
   ```

3. 等 GitHub Actions 的 **Release N.E.K.O Plugin** workflow 成功，确认 Release 三个资产齐全：

   - `neko_yandere.neko-plugin`
   - `neko_yandere.market-release-check.txt`
   - `market-evidence.json`

   复核：`/releases?per_page=1`、`/actions/runs?per_page=3`。

> `release.yml` 是官方受管模板（`managed-template: plugin-market-actions-v1`），
> 不要手改；权限必须是 `contents: write` + `id-token: write` + `attestations: write`。

## 版本历史

| 版本 | 说明 |
|---|---|
| `1.4.0` | 占有·控制强化 + 防重复：MAX possessive/abandon 各扩到 12 句/语言（全库 408 句）；新增“占为己有/控制每一处言行/深爱到发疯”台词与提示词；选句器改 LRU 轮转、新增“不要重复上一轮台词”提示；short_description 与四语言文案更新。 |
| `1.3.0` | MAX 档整档重做为「疯批腹黑病娇」：不是黏人/病态美，而是笑着设局、给选项、定规则、算准你会心软的腹黑终盘 BOSS；tier5 全部 72 句重写（含被抛弃线）；提示词加入腹黑/疯批表演方式；档位名改为「MAX·疯批病娇」。 |
| 1.2.0 | 新增「被抛弃/挽留」情绪与失控度机制：说走/冷落触发 mood=abandon，五档不同表现（MAX 档为病态美式失控），连续触发升级提示词里的慌乱程度、正常互动清零；台词库扩到 360 句（3 语言 × 5 档位 × 6 情绪 × 4 力度点）。 |
| `1.1.0` | 档位重做：五个档位气质差别明显（甜软 → 酸 → 命令式占有 → 低气压黑化 → 病态美 MAX）；台词库按档位签名词重写，测试强制档位隔离；提示词加入逐档表演方式（语速/停顿/气声/誓言感）；i18n 与文档同步。 |
| `1.0.1` | 显式声明 `plugin_sdk.main_agent.messages:push` 与 `system.network:connect`（仅 loopback `127.0.0.1:48911`）；功能与 1.0.0 相同，消除市场权限扫描警告。 |
| `1.0.0` | 初始发布：五个档位 + 每档独立 0-100 进度条；300 句中文/日语/英语台词库（5 情绪 × 4 力度点）；`neko_yandere` LLM 工具 + 13 个入口；Hosted UI 面板；定时病娇（默认关闭、跟随宿主主动搭话、最短 5 分钟、免打扰）；停一停安全刹车。 |

### v1.4.0 发布资产

- GitHub Release：`https://github.com/mintpixiu/n.e.k.o_plugin_neko_yandere/releases/tag/v1.4.0`
- tag：`v1.4.0`
- `neko_yandere.neko-plugin`：安装包，sha256 以 Release 资产与 `market-evidence.json` 为准
- `neko_yandere.market-release-check.txt` / `market-evidence.json`：随 Release 一起上传

### v1.3.0 发布资产

- GitHub Release：`https://github.com/mintpixiu/n.e.k.o_plugin_neko_yandere/releases/tag/v1.3.0`
- tag：`v1.3.0`
- `neko_yandere.neko-plugin`：安装包，其 sha256 以 GitHub Release 资产与
  `market-evidence.json` 里记录的值为准
- `neko_yandere.market-release-check.txt` / `market-evidence.json`：随 Release 一起上传

### v1.2.0 发布资产

- GitHub Release：https://github.com/mintpixiu/n.e.k.o_plugin_neko_yandere/releases/tag/v1.2.0
- tag：1.2.0
- 
eko_yandere.neko-plugin：安装包，其 sha256 以 GitHub Release 资产与
  market-evidence.json 里记录的值为准
- 
eko_yandere.market-release-check.txt / market-evidence.json：随 Release 一起上传

### v1.1.0 发布资产

- GitHub Release：`https://github.com/mintpixiu/n.e.k.o_plugin_neko_yandere/releases/tag/v1.1.0`
- tag：`v1.1.0`
- `neko_yandere.neko-plugin`：安装包，其 sha256 以 GitHub Release 资产与
  `market-evidence.json` 里记录的值为准
- `neko_yandere.market-release-check.txt` / `market-evidence.json`：随 Release 一起上传

### v1.0.1 发布资产

- GitHub Release：`https://github.com/mintpixiu/n.e.k.o_plugin_neko_yandere/releases/tag/v1.0.1`
- tag：`v1.0.1`
- `neko_yandere.neko-plugin`：安装包，其 sha256 以 GitHub Release 资产与
  `market-evidence.json` 里记录的值为准
- `neko_yandere.market-release-check.txt` / `market-evidence.json`：随 Release 一起上传

### v1.0.0 发布资产

- GitHub Release：`https://github.com/mintpixiu/n.e.k.o_plugin_neko_yandere/releases/tag/v1.0.0`
- tag：`v1.0.0`；Release 已发布，资产与校验值见
  `market-evidence.json`（该版本的市场检查里有一条权限扫描提示，1.0.1 已消除）

## Market 投稿（可选，后续手动）

GitHub Release 就绪后，到 N.E.K.O 插件市场 `https://market.project-neko.cn/#/upload` 提交仓库地址，
按引导填写名称 / 分类 / 标签。首次投稿通过后，后续版本用同一个申请发 Revision（附新 commit SHA）。
