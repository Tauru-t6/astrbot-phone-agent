# Phone Control · AstrBot 手机控制插件

[完整中文教程](README.zh-CN.md) · [English guide](README.en.md) · [界面任务与双设备](docs/UI_TASKS.md) · [更新日志](CHANGELOG.md) · [0.12 升级说明](docs/RELEASE_0_12.md) · [App API v2](docs/APP_API_V2.md)

没人用我就不更新.jpg

能不能让bro某次醒来获得一堆下载量（）star就不要求了

让 AstrBot 通过聊天了解和控制 Android 手机。**0.12 起，两台手机各司其职**：

- **主力机（Phone Control 个人版）** —— 感知 + 提醒 + 夜间守护。上报电量、前台应用、使用时长，同步 Health Connect 健康，转发通知，创建提醒；深夜刷视频时先警告，宽限后可强制暂停应用（演练模式默认不真停）。**不再接受远程操控**：没有点击、滑动、输入、截屏，也没有界面自动化。
- **Bot 专用机（Phone Control Bot）** —— 唯一的操控执行端。结构化命令加已批准的界面任务：打开应用、按节点点击、输入已批准文字、滚动返回，逐步执行并重新读屏核验结果。

一分为二的理由很简单：主力机放着聊天记录、支付和健康数据，不该同时开一个远程操控面；操控类自动化放在专用机上，出错也不伤主力机。两版 App 独立包名、可并装，设备按「我的手机 / Bot 的手机」分别选择，Bot 离线不会转而操作主力机。

**0.12.0（配套 App 0.6.0）**：架构收敛为双端分工。移除 Operit 后端与其全部入口；个人版收窄为感知/提醒/夜间守护（含新的服务端动作白名单）；`phone_action` 改变手机的动作一律先走用户批准的提案；Relay 队列原子持久化并支持幂等提交；扫码配对中断后可从面板直接恢复。已核验结果回传、参数化收藏、接手续跑和限额 Bot 日程等 0.11 能力全部保留。

**0.12.1（配套 App 0.6.1）**：0.12.0 的修订版，补齐聊天入口的批准步骤、夜间守护对采样时间的检查，以及 App 对出站凭据的来源校验，详见 [0.12.1 修订说明](docs/RELEASE_0_12_1.md)。

从 0.11 升级的用户注意：**Operit 后端已整体移除**（`control_backend=operit` 不再可用，默认 `app`），`operit_task` 系列工具、面板任务卡与 `trigger_workflow` 同步下线。个人版 App 若曾用旧版操控主力机，升级后会被服务端与手机端双重拒绝，迁移到 Bot 机即可。

## 5 分钟上手

1. **装插件**：AstrBot 插件市场搜索 `Phone Control` 安装，或按[安装与升级](#安装与升级)用 Git 拉取。
2. **装 App**：从 [App Releases](https://github.com/Tauru-t6/astrbot-phone-agent-app/releases/latest) 下载两版 APK——主力机装个人版，Bot 机装 Bot 版。两台都启动 Shizuku 并授权（主力机只为夜间守护的暂停/恢复保留 Shizuku，其余功能不需要）。
3. **扫码连接**：WebUI「扫码连接手机」按用途生成 120 秒一次性配对码（`bot` 或 `personal`），手机端扫码即获得设备专用凭据。传统方式仍可手填三字段：

   | 字段 | 填什么 |
   | --- | --- |
   | 插件地址 | `http://<你的服务器>:6185/api/plug/astrbot_plugin_phone_agent` |
   | 插件令牌 | AstrBot 面板登录后的 Dashboard JWT |
   | 手机共享 Token | 插件配置里的 `app_shared_token` |

4. **测连接**：App 里点「测试已保存连接」，显示「设备直连 / 已连接」就通了。
5. **说一句话**：QQ 里问「看看手机电量」；让 Bot 机执行的动作（打开应用、回桌面）会先发一条待批准任务，回「可以」才执行。

卡住先看[排障与开发](#排障与开发)：三处最常见是服务器地址写成局域网、JWT 过期、Shizuku 没启动。**0.12 新增防呆**：换了服务器地址但令牌留空时，App 会清掉旧凭据而不是把它发给新服务器。

## 双端能力一览

| 能力 | 主力机（个人版） | Bot 专用机（Bot 版） |
| --- | --- | --- |
| 状态/电量/前台应用/使用统计 | ✅ | ✅ |
| Health Connect 健康同步、通知转发、本地提醒 | ✅ | —（Bot 版无健康 SDK 与通知读取） |
| 夜间守护（警告 + 演练/强制暂停视频应用） | ✅ | — |
| 聊天提醒（到期回原会话） | ✅ | — |
| 白名单固定动作（`phone_action`） | 仅感知与暂停/恢复类 | 全量（改动类一律先走提案批准） |
| 界面任务（观察→选择→执行→核验） | 发起与审批（控制面） | ✅ 唯一执行端 |
| 截屏/读屏/点击/滑动/输入 | ❌ 双端拒绝 | ✅（危险动作需手机端确认） |
| 任务收藏、续跑、限额 Bot 日程 | 发起与审批 | ✅ |
| 扫码配对与设备自检 | ✅ | ✅（定向轮询） |

`adb` 保留为诊断后端；旧配置值 `phone_buddy`、`native_app`、`own_frontend` 映射为 `app`，`operit`/`operitai` 等旧值一律落到 `app`。

## 整体结构

```text
聊天平台 ──> AstrBot：理解请求、选择工具、检查授权
                │
                └─ astrbot-phone-agent
                    ├─ 主力机：状态/健康/通知/提醒 + 夜间守护
                    └─ Bot 机：结构化命令 + 已批准界面任务
                          └─ 直连失败 ──> Relay ──> 手机轮询

小米运动健康 ──> Health Connect ──> 个人版 App ──> 健康快照 ─┐
             └─> 独立 xiaomi-sync ──> SQLite ────────┴─> phone_health（单选一来源）
Private Companion <── 可选 companion-context 手机 / 健康摘要
```

聊天在 QQ 等 AstrBot 会话中进行，App 专注设备。手机指令、聊天、健康同步是三条独立链路，不需要为健康查询保持 ADB 常连。

## 安装与升级

要求 AstrBot 4.22+（面板功能建议 4.25+）。插件市场安装，或：

```bash
cd <astrbot-data>/plugins
git clone https://github.com/Tauru-t6/astrbot-phone-agent.git astrbot_plugin_phone_agent
```

目录内应直接有 `main.py`、`device_app.py`、`task_runner.py`、`care_scheduler.py`、`storage.py`、`http_transport.py`、`metadata.yaml` 和 `pages/`。Release ZIP 同样保持这个布局，不要多套一层目录。

**从 0.11 升级**：备份插件配置与提醒、策略、任务状态文件（放 `plugins/` 之外）→ 替换插件目录 → WebUI 重载。systemd user 部署：

```bash
systemctl --user restart astrbot.service
journalctl --user -u astrbot.service -n 100 --no-pager
```

Git 安装更新：`git pull --ff-only`。旧配置里的 `operit_*`、`max_background_tasks`、`tasks_path` 字段会被忽略，可手动清掉。

### Windows 部署

插件本体纯 Python，Windows 可直接跑：

```powershell
uv tool install astrbot && astrbot   # 或 python -m pip install astrbot
```

插件目录在 `<astrbot-data>\plugins\astrbot_plugin_phone_agent`；重启即结束进程重跑；开机自启用任务计划程序或 NSSM。Relay 与 xiaomi-sync 的 `.service` 模板不适用，参数用环境变量/计划任务传，见各自目录说明。ADB 诊断需要 `adb.exe` 在 `PATH`。

## 通用授权

先填 `allowed_user_ids`（逗号分隔的聊天平台用户 ID）。默认没有白名单且未开启可选授权扩展时，手机工具拒绝调用。已有 Private Companion 的用户可显式开启 `use_private_companion_auth` 复用授权；扩展不可用时按拒绝处理。详见[可选授权说明](extensions/private_companion_auth.md)。

## 操控与审批（安全模型）

**任何改变手机的动作，默认都要人点头**。三层防线：

1. **服务端提案制**：`phone_action` 的可变动作（打开/关闭应用、点击、输入、锁屏等）一律生成待批准任务；仅显式开启 `allow_legacy_direct_phone_action`（只对 ADB 诊断后端有意义）才允许旧式直发。主力机上的感知类动作（状态、电量、定位、使用统计）无需提案。
2. **范围审批**：界面任务绑定设备、应用、允许输入的原文、完成条件与步数预算，批准在 App「待你决定」或手机悬浮卡片完成；模型只能选节点，不能自造坐标或扩大范围。
3. **手机端确认**：截屏、读屏、点击、输入、定位等危险动作在手机上弹确认，可在「隐私与自动化」逐项放行（默认仅截图免确认；连续界面任务需在 Bot 机上显式开启「读取界面节点」+「操作界面」并启用 Phone Control 输入法）。

```text
你：帮我把抖音暂停
她：已在手机上发起待批准任务：暂停 com.ss.android.ugc.aweme.lite。回「批准」执行，180 秒内有效。
你：批准
她：照做了（核验通过 1 步）。
```

执行后每一步重新读屏判定成功，命令返回成功不算数；停止、超时、观察过期、你正在用手机（`user_active`）都会让任务停下并说明原因。取消会阻止后续步骤，已发出的动作可能仍完成，结果未知时先检查手机，**不自动重放**。

界面任务结果只回传用户选定的字段（标题必选，作者/时长/URL 可空），1–10 条，全部来自重新读屏核验过的页面事实，模型不能编造。详见[界面任务说明](docs/UI_TASKS.md)。

## 应用管控与守夜

开启 `enable_policy_tools` 后：

- `phone_app_policy` 单应用禁用/恢复，可指定分钟后自动恢复；插件核验实际暂停状态。
- `phone_sleep_mode` 临时限制视频应用，可指定 `packages` 与豁免。
- **夜间守护**（`enable_night_guard`）：深夜连续刷目标应用先发警告，宽限期后（演练模式默认）记录、或（管理员关闭 dry_run 后）真暂停应用，到期自动恢复。0.12 起：警告发送失败绝不进入宽限倒计时；强制执行前必须拿到**晚于宽限截止的新采样**（同设备、同前台包、亮屏、Shizuku 就绪），缓存心跳不算数。
- `app_aliases_json` 把应用名映射为包名；`sleep_guard_packages` / `sleep_guard_exempt_apps` 控制目标与豁免。

保护列表包含系统 UI、设置与控制端包名。这些是按用户请求执行的策略，不是持续监控。Shizuku 重启、手机离线、厂商限制都会影响执行。

## 提醒、时间线与通知

`phone_reminder` 添加/列表/取消，到期发回创建提醒的聊天会话；App 侧另有提醒接口，到期事件同步手机并弹本地通知。待办、回执和时间线原子持久化，UUID 去重；服务器重启后 24 小时内逾期的提醒补发，更早的只记过期。0.12 起：聊天提醒投递失败（含宿主明确拒绝）会保留待重试，不会记成已发送。

```text
30 分钟后提醒我喝水
看看还没到期的提醒
取消刚才那条提醒
```

个人版 App 开通知读取权限后，`phone_notifications` 可查手机通知（有人找我吗、错过来电），Bot 版无此能力。

## 定位与地图联动

开启 `enable_location_tool` 后，`phone_location` 按需读取一次位置，不后台追踪；高精度与地址请求需会话确认，手机端另有确认弹窗。App 返回原生 WGS84，插件不按地理范围猜坐标、不伪造转换值。百度地图 MCP 需 BD09LL，无转换工具时明确提示需要转换。见[百度地图 MCP 对接说明](docs/BAIDU_MAP_MCP.md)。

## 小米运动健康

健康查询与控制模式独立，`enable_health_tools` 开启后二选一来源，同次查询不叠加：

**Health Connect（推荐）**：在 Health Connect 中选定实际写入记录的 App（国区小米运动健康默认隐藏 Health Connect 入口，需自行解决写入），到个人版 App「我的 → Health Connect」填该 App 包名、授读取权限并开启同步。App 约每 15 分钟按日上传步数/睡眠/心率/血氧/热量，缺失不补零。

**xiaomi-sync / SQLite（后备）**：部署 [xiaomi-health-sync](https://github.com/ridd1ot/xiaomi-health-sync)，用 [`deploy/xiaomi-sync/`](deploy/xiaomi-sync/README.md) 的 systemd timer 每 30 分钟同步到 `health.db`，路径填进 `health_db_path`。支持 1–30 天查询，含体重/血压等扩展表。

`health_data_source`：`auto`（手机快照新鲜则优先，否则回退 SQLite）/ `health_connect`（只用手机）/ `health_db`（只用 SQLite）。响应带实际 `source`、`available`、`fresh` 与同步状态；超 180 分钟标记过期。详见 [Health Connect 接入与数据使用](docs/HEALTH_CONNECT.md)。

```text
今天走了多少步
昨晚睡了多久，深睡和浅睡怎么样
最近一周心率和血氧记录怎么样
```

## Private Companion 扩展

- **授权复用**：`use_private_companion_auth`，见[扩展说明](extensions/private_companion_auth.md)。
- **主动关怀桥接**：`companion-context/` 是独立可选插件，单独安装为 `astrbot_plugin_phone_companion_context`。默认关闭，需开启 `relationship_mode_enabled`、配置独立 `allowed_user_ids` 并满足私聊检查；0.12 起每轮评估前复核主插件开关与当前白名单，关闭后不再调用桥接。手机状态摘要来自主力机新鲜心跳，健康遵循主插件来源选择；不把屏幕原文交给关怀模型。详见[7.x 适配与自主决策](docs/PRIVATE_COMPANION_719_ADAPTATION.md)。

## Relay 兜底部署

Relay 是 `deploy/relay/relay_server.py`，纯标准库，作为直连不可达时的任务队列：

1. 脚本放固定目录，建可写状态目录；改 `phone-agent-relay.service` 模板的 `ExecStart`、`RELAY_STATE`、`ReadWritePaths` 与随机 `RELAY_TOKEN`。
2. systemd 安装启动，HTTPS 反代提供公网入口；插件填同一 `relay_base_url` / `relay_token`。
3. App 直接轮询（Bot 版定向轮询 `targeted_only`）；长任务在 5 分钟租约到期前 `POST /renew`，完成后 `POST /result`。

**0.12 队列语义**：入队/领取/完成先写盘成功再更新内存（写盘失败返回 503，不产生幽灵任务）；`POST /task` 支持 `idempotency_key` 去重；同设备重复提交结果幂等成功；`unknown` 状态在保留期内跨重启可查，普通任务不自动重放。限流默认普通 120 次/分钟、创建 30 次/分钟（`RELAY_RATE_LIMIT` / `RELAY_TASK_RATE_LIMIT`）。等待超时不等于手机未执行，旧任务可能稍后完成。

## WebUI 与文件配置

Phone Control 面板提供后端连接测试、配置修改、健康摘要、按需应用策略、守夜控制、一次性定位、扫码配对、设备列表、提醒和审计，支持自动刷新。

| 配置 | 内容 |
| --- | --- |
| `app_command_timeout_seconds` | App 命令共享的总等待时限 |
| `allow_legacy_direct_phone_action` | 旧式直发改动动作的显式开关（仅 ADB 诊断后端场景） |
| `reminders_path` | 提醒与 App 幂等回执，含提醒正文 |
| `app_state_path` | 最近 100 条 App 时间线，含事件正文 |
| `policy_state_path` | 应用策略及恢复时间 |
| `audit_log_path` | 操作元数据审计 |
| `adb_*` / `command_timeout_seconds` | 旧 ADB 诊断配置 |

Token 字段不回显，留空保留原值。提醒、时间线正文属个人数据，备份与发布时应排除。

## 排障与开发

- **401/403**：区分手机共享 Token、Relay Token、Dashboard 令牌、聊天 OpenAPI Key，不能互换。
- **换了服务器地址后连不上**：0.12 的凭据按「协议+主机+端口」绑定来源，换源会清旧凭据——重新扫码或重填令牌即可，这是防泄露设计。
- **主力机不能截屏/点击**：预期行为。操控类一律去 Bot 机；个人版手机端和服务端会各自拒绝。
- **手机离线**：检查 App HTTP 服务、内网/Tailscale 路由和后台策略；App 状态同步成功不等于服务器能反向直连手机。
- **重启后 Shizuku 不可用**：按 Shizuku 页面重新启动并检查授权。
- **健康无数据/过期**：核对 `health_data_source` 与实际返回来源；Health Connect 检查写入 App、授权和上传；SQLite 检查同步工具与路径。
- **扫码中断后配不上**（已兑换未注册）：面板对同一设备 ID 生成替换码即可恢复，撤销后重配也走得通。

```bash
python -m pip install quart pytest
python -m pytest tests -q
node --test tests/test_dashboard.js
```

（Windows 测试环境需补装 `tzdata`，见 [0.12 发布说明](docs/RELEASE_0_12.md)。）

## 致谢

本项目在 AI 编程助手协作下持续完善。感谢 [AstrBot](https://github.com/AstrBotDevs/AstrBot)、[Shizuku](https://github.com/RikkaApps/Shizuku)、[Tailscale](https://github.com/tailscale/tailscale) 和健康同步相关开源项目；早期版本的 Operit 桥接（[Operit](https://github.com/Mavaebrook/Operit)）完成了它的历史使命。欢迎通过 Issue 提供可复现问题与脱敏日志。

## 许可证

本仓库自有代码采用 [MIT License](LICENSE)。可选联动插件及第三方依赖遵循各自许可证，MIT 授权不覆盖 Private Companion 上游代码或服务器本地修改。
