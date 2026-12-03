# 0.12.0 升级说明（配套 App 0.6.0）

发布日期：2026-12-02。这一版是架构收敛：双端分工定形，Operit 后端退役。

## 必读变更

**1. Operit 后端整体移除。** `control_backend` 只剩 `app`（默认）与 `adb`（诊断）；旧值 `operit` / `operitai` 一律落到 `app`。`operit_task` / `operit_task_status` / `operit_task_cancel` / `operit_task_retry` 聊天工具、面板任务卡与 `trigger_workflow`（ADB 广播桥）全部下线。仍在用 Operit 的部署请改用自有 App：Bot 机装 Phone Control Bot 走界面任务。

**2. 个人版收窄为感知 + 提醒 + 夜间守护。** 服务端与手机端双重执行 `PERSONAL_ALLOWED_ACTIONS` 白名单：状态、电量、前台应用、使用统计、定位、通知、提醒、暂停/恢复应用。截屏、读屏、点击、滑动、输入、界面任务在主力机上会被拒绝（错误码 `personal_action_not_allowed` / `action_not_allowed`）。个人版 Manifest 移除了 `UiInputMethodService` 注册，首页文案改为「守护与提醒已就绪」。

**3. 改动类动作一律先提案。** `phone_action` 的可变动作（打开/关闭应用、点击、输入、锁屏、唤醒、返回桌面等）默认全部生成待批准任务，与 `enable_task_execute` 开关无关。需要旧行为的 ADB 诊断场景显式开启 `allow_legacy_direct_phone_action`。`DANGEROUS_ACTIONS`（手机端确认清单）保持原集合：`open_app`/`back`/`home`/`unsuspend_*` 故意不在其中——它们是已批准 Bot 任务的首步和夜间守护自动恢复路径。

**4. 凭据绑定来源（App 0.6.0）。** 每个令牌记录其 `scheme://host:port` 来源；换服务器地址或 HTTPS 降级且未填新令牌时清空旧凭据，所有出站请求发送前做 fail-closed 校验。扫码配对写入来源并清空遗留的 OpenAPI Key。这是审查 R05 的修复：旧 Dashboard JWT 不会再被发往新地址。

## 审查修复对照（2026-12-01 报告）

| 项 | 修复 |
| --- | --- |
| R01 | 主动发信区分成功/宿主拒绝/超时/异常，警告失败不进宽限；强制暂停前必须有晚于宽限截止的新采样（强制探测，`reported_at > deadline`），缓存心跳不够格 |
| R02/R06/R12 | 随 Operit 移除根除（模型自证确认、仅 Relay 报错、共享队列误领） |
| R03 | 见上文「3」；`phone_observe`/`phone_usage`/`phone_location` 走 `app` 后端（`phone_observe` 另保留 `adb` 诊断分支） |
| R04 | Relay 入队/领取/完成先写盘成功再换内存（失败返回 503）；`idempotency_key` 去重；同设备重复提交结果幂等 |
| R05 | 见上文「4」 |
| R07 | 配对兑换后未注册（响应丢失/保存失败）可从面板对同一设备 ID 生成替换码恢复；校验同时查 Fleet 与 PairingStore |
| R13 | `unknown` 状态进入合法状态集，保留期内跨重启可查 |
| R08（App） | 本机快捷操作补 `targetDeviceId`，Bot 首页截屏/定位/电量按钮可达执行器 |

未包含在本版：R09–R11、R14–R18 及换机/退役正式流程（本次主力机迁移通过编辑设备注册文件完成，未来会提供正式接口）。

## 升级步骤

1. 备份插件配置与 `plugin_data/astrbot_plugin_phone_agent/` 下的状态文件。
2. 替换插件目录（或 `git pull --ff-only`），重载插件 / 重启 AstrBot。
3. 两台手机升级到 App 0.6.0（个人版与 Bot 版）。旧版 App 配对新凭据可用，但缺少来源绑定与新白名单。
4. 清理配置中已忽略的 `operit_*`、`max_background_tasks`、`tasks_path` 字段（可选）。
5. 验证：QQ 问「看看手机电量」走个人版；对 Bot 机发起「打开哔哩哔哩搜索××」确认提案-批准-核验链路。

## 测试与验收记录

- 服务端：`python -m pytest tests -q` 641 passed + 323 subtests；`node --test tests/test_dashboard.js` 15/15（Operit 用例移除，UI 任务夹具重定向为 Bot 执行 + Personal 请求方）。
- Android：两 flavor 单测全绿（Personal 71 / Bot 57 项）；personalDebug / botDebug APK 构建成功。
- 真机：荣耀主力机（Android 15，App 0.6.0-debug）配对注册、状态心跳、Health Connect 直读、xiaomi-sync 后备均已验证；Bot 机（GSI Android 11）安装配对验证完成。
- 已知限制：Windows 测试环境需 `pip install tzdata`；R16 宿主面板最低版本矩阵待真机复核；真机 OCR、日程长期运行记录仍按[0.11 发布说明](RELEASE_0_11.md)的待验收清单跟踪。
