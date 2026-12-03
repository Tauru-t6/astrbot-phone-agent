# 0.12.1 修订说明（配套 App 0.6.1）

发布日期：2026-12-03。这一版只做修订，回应 [2026-12-03 复核报告](../../PROJECT_RECHECK_2026-12-03.zh-CN.md) 对 0.12.0 / 0.6.0 的返修意见，没有新增功能。

升级前请先看下面「行为变化」一节：有三处与 0.12.0 的实际行为不同。

## 行为变化

**1. 聊天里暂停应用不再有死胡同。** 0.12.0 里，`phone_action(suspend_app)` 会提示改用 `phone_task_propose`，但后者在任务执行开关关闭时直接拒绝，用户拿不到可批准的记录。现在 `phone_app_policy(disable)` 和 `phone_action(suspend_app)` 都直接生成待批准的提案，与 `enable_task_execute` 无关；批准前不会向手机发送任何命令。提案绑定发起的用户、设备、操作和应用包，其他已授权用户不能代为批准。恢复应用（`enable` / `unsuspend_app`）保持直接执行，不需要批准。

**2. 聊天截屏只发给 Bot 机。** 个人版从 0.6.0 起拒绝截屏命令，但服务端仍把聊天里的截屏请求发往个人机，使用旧版 App 的用户没有这层保护。现在 `phone_screenshot` 只在 Bot 机上执行；没有登记 Bot 机时返回 `bot_device_required`。

**3. 固定步骤任务只对个人机执行暂停/恢复。** `phone_task_propose` 的执行目标固定是个人机，而个人机只接受感知与暂停/恢复，所以「回到桌面」「打开某应用」这类固定任务不再能通过它执行——它们本来就是操控，应改用 `phone_ui_task` 指向 Bot 机。`task_execute_allowed_actions` 的默认值相应改为 `suspend_app,unsuspend_app`。升级前留下的、含操控动作的待批准记录会在批准时被拒绝（`personal_action_not_allowed`），不会发给手机。

## 复核返修对照

| 项 | 这一版的修复 |
| --- | --- |
| R01 | 夜间守护的实时探测只接受手机自己上报的采样时间 `reported_at`；缺失、超前超过 5 分钟的样本一律不触发暂停，不再用服务器收件时间顶替。宿主 `send_message` 返回 `None`（无明确回执）与返回 `False` 同样视为未送达，不进入宽限期。App 的 `status` / `quick_status` / `foreground_app` 输出补充 `reported_at`（epoch 秒，与心跳一致）。 |
| R03 | 见上文「1」「2」「3」。批准固定步骤任务时重新核对设备角色与角色修订号。 |
| R05 | App 的全部出站请求（含此前遗漏的聊天流与 Relay 续租）都从同一份配置快照取地址、令牌和绑定来源，并发修改设置不会读到混合版本。绑定来源为空的凭据一律不发送。从 0.5.x 升级的安装在启动时做一次迁移：把尚无绑定的令牌绑定到它当前发往的地址；已有绑定不会被改写。设备凭据被撤销时同时清除来源记录。 |
| R04（补充） | 插件投递命令到 Relay 时带上稳定的 `command_id` 作为幂等键，响应丢失后重试不会产生第二个任务；同一幂等键携带不同内容或目标时 Relay 返回 `idempotency_key_conflict`，不再悄悄返回旧任务。 |
| R10 | Bot 日程是否可启动改用手机的采样时间判断，不再用服务器的收件时间。一小时前的样本、没有采样时间的样本、未来时间的样本都不会启动日程。 |
| R12 | 升级前入队的无目标自然语言任务不再被任何手机领取；它们保持 `pending` 直到按原有规则过期，期间仍可查询。 |
| R15 | 关怀调度每一轮以及每次调用桥接前都重新核对插件开关、调度开关和用户授权；三种撤权方式下桥接调用次数均为 0。白名单为空时不做任何主动关怀，与夜间守护的既有规则一致。 |
| R17 | `tzdata` 声明为 Windows 平台依赖（`sys_platform == "win32"`）。 |
| 文档 | `README.zh-CN.md` / `README.en.md` 按双机分工重写，不再把 Operit 写成默认后端。`phone_ui_task`、`phone_task_propose` 等工具描述与实际行为一致（模型此前会按旧描述把界面任务发给个人机）。`night_guard_packages` 留空时使用内置列表，配置说明已改为与此一致。0.12.0 说明中「`phone_observe` 固定要求 `app` 后端」不准确：它保留 `adb` 诊断分支，此处一并更正。 |

**App 0.6.1**

- 个人版 lint 的 `ForegroundServiceType` 错误已修复：lint 只认 flavor 清单里的服务声明，个人版清单补上了与 Bot 版相同的声明。两个 flavor 的 lint 均为 0 错误；APK 中的前台服务类型与权限保持不变，个人版仍不包含任务输入法。
- 界面任务的执行设备下拉框只列出 Bot 手机；没有可用的 Bot 时显示提示并禁用提交。未分配用途的设备可以从同一面板设置为 Bot 手机。
- 状态输出带 `reported_at`（见 R01）；凭据来源校验见 R05。

## 未包含在本版

R09（直连自检区分注册、下行与 Relay）、R11（同一设备多条日程的额度预留）、R14（回执文件中敏感内容的留存）、R16（Dashboard 的最低宿主版本）、R18（Bot 安装包中移除通知监听实现类），以及换机/退役的正式流程。这些不影响有人值守的试用。

## 升级步骤

1. 备份插件配置与 `plugin_data/astrbot_plugin_phone_agent/` 下的状态文件，以及 Relay 的状态文件（如果在用 Relay）。
2. 替换插件目录并重启 AstrBot；如果在用 Relay，同时替换 `deploy/relay/relay_server.py` 并重启 Relay。
3. 两台手机升级到 App 0.6.1。**个人机必须升级**：0.6.0 的状态输出没有采样时间，0.12.1 的夜间守护不会据此暂停应用。
4. 如果之前手动改过 `task_execute_allowed_actions`，请确认它包含 `suspend_app,unsuspend_app`，否则聊天里批准的暂停会在执行时被拒。
5. 验证：在 QQ 里说「暂停抖音」，应收到待批准提示，批准后应用被暂停；批准之前手机上不应有任何变化。说「看看 Bot 手机的屏幕」，截图应来自 Bot 机。

## 测试记录

- 服务端：`python -m pytest tests -q` 653 passed + 339 subtests（0.12.0 为 641）；`node --test tests/test_dashboard.js` 15/15。
- 新增回归：`tests/test_role_boundary.py`（聊天入口在任务开关两种状态下的提案与批准、个人机不接收 Bot 专用命令、旧提案在批准时被拒、关怀调度撤权）；`tests/test_p1_architecture_regressions.py` 补充 Relay 幂等冲突、旧队列任务不被领取、日程时效四类输入。
- Android：个人版单测 79 项、Bot 版 65 项，全部通过；两个 flavor 的 lint 均为 0 错误；两个 Debug APK 构建成功。
- 未做的验证：真机上的夜间守护暂停、聊天截屏到达 QQ、Bot 机扫码配对后的注册状态，都还需要实机确认。夜间守护在验收前沿用 `night_guard_dry_run=true`。
