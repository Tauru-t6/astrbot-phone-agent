# Phone Control · AstrBot 手机控制插件

[项目主页](README.md) · [English guide](README.en.md) · [界面任务与双设备](docs/UI_TASKS.md) · [更新日志](CHANGELOG.md) · [0.12 升级说明](docs/RELEASE_0_12.md) · [App API v3](docs/APP_API_V2.md)

让 AstrBot 通过聊天了解和控制 Android 手机。插件版本 **0.12.2**，配套 Android App **0.6.2**，分为两个安装包：

- **个人版（Phone Control）**：装在主力机上，负责感知、提醒和夜间守护。它上报电量、前台应用和使用时长，同步 Health Connect 健康，转发通知，创建提醒，并在深夜刷视频时警告、暂停和恢复应用。**不接受远程操控**：没有截屏、读屏、点击、滑动、输入，也没有界面自动化。
- **Bot 版（Phone Control Bot）**：装在 Bot 专用机上，是唯一执行远程控制和已批准界面任务的设备，可打开应用、按节点点击、输入已批准的文字、滚动和返回。

两版 App 包名独立，可以并装。这样分工的原因是主力机上有聊天记录、支付和健康数据，不适合同时开放远程操控；操控类自动化放在专用机上，出错也不会波及主力机。

`control_backend` 只有两个取值：`app`（默认，唯一的产品模式）和 `adb`（仅用于诊断）。旧配置值 `phone_buddy`、`native_app`、`own_frontend` 会被当作 `app`，其他无法识别的值也一律落到 `app`。从 0.11 及更早版本升级时，配置里残留的旧后端取值同样按 `app` 处理，不需要额外迁移。

Android App：[AstrBot Phone Agent App](https://github.com/Tauru-t6/astrbot-phone-agent-app)。

## 双端能力一览

| 能力 | 主力机（个人版） | Bot 专用机（Bot 版） |
| --- | --- | --- |
| 状态、电量、前台应用、使用统计 | 支持 | 支持 |
| Health Connect 健康同步、通知转发、本地提醒 | 支持 | 不支持（Bot 版没有健康 SDK 和通知读取） |
| 夜间守护（警告、暂停或恢复视频应用） | 支持 | 不支持 |
| 聊天提醒（到期发回原会话） | 支持 | 不支持 |
| 固定动作（`phone_action`） | 仅感知类与暂停/恢复类 | 不经此工具，走界面任务 |
| 界面任务（观察、选择、执行、核验） | 通过聊天发起和批准 | 唯一执行端，可审批本机任务 |
| 截屏、读屏、点击、滑动、输入 | 手机端与服务端都拒绝 | 支持（危险动作需手机端确认） |
| 任务收藏、接手续跑、Bot 日程 | 扫码凭据限本机范围 | 管理本机任务并执行 |
| 扫码配对与设备自检 | 支持 | 支持 |

## 一、整体结构

```text
聊天平台 -> AstrBot -> astrbot_plugin_phone_agent
                         |-- 主力机（个人版）：状态/健康/通知/提醒 + 夜间守护
                         \-- Bot 专用机（Bot 版）：已批准的界面任务
                               \-- 直连失败 -> Relay -> 手机轮询

小米运动健康 -> Health Connect -> 个人版 App -> 健康快照 --+
             \-> 独立 xiaomi-sync -> SQLite ----------------+-- phone_health（单选一个来源）
```

聊天在 QQ 等 AstrBot 会话中进行，App 只负责设备侧。手机控制、聊天和健康同步是三条独立链路，健康查询不要求服务器保持 ADB 连接。

两台手机各自注册，插件按设备分别保存注册信息、状态和任务路由。Bot 机离线时，插件不会转而操作主力机。

## 二、前置条件

- 核心插件要求 AstrBot 4.22+，专属 Phone Control 管理页面需要 AstrBot 4.25+。
- 主力机安装个人版，Bot 专用机安装 Bot 版，两台都安装 Shizuku。
- 手机与服务器通过可信局域网或同一个 Tailscale tailnet 互访；也可以部署 Relay 作为兜底（见「Relay 兜底部署」）。
- 手机上启动 Shizuku 并给对应的 App 授权。主力机只为夜间守护的暂停/恢复保留 Shizuku，其余功能不需要。

手机可以使用 Wi-Fi 或移动数据。Shizuku 在手机重启后通常需要重新启动一次。

## 三、配置 Tailscale

服务器和手机不在同一局域网时，建议使用 Tailscale。按「服务器、手机、连通测试」的顺序操作。

### 3.1 服务器安装

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

浏览器会打开授权页面。登录后执行：

```bash
tailscale status
tailscale ip -4
```

服务器应出现在设备列表中，并得到一个 `100.x.y.z` 地址。

### 3.2 手机安装

1. 在手机安装 Tailscale。
2. 用和服务器相同的账号或 tailnet 登录。
3. 打开 Tailscale VPN。
4. 在系统电池设置中允许 Tailscale 在后台运行，否则锁屏或使用移动数据时可能断线。
5. 记下手机的 `100.x.y.z` 地址。

### 3.3 验证连通性

在服务器执行：

```bash
tailscale ping PHONE_TAILSCALE_IP
```

能看到 `pong from ...` 即为通。如果只有手机能访问服务器，请检查手机 Tailscale 是否在线、VPN 是否被省电策略暂停，以及 tailnet ACL 是否允许两台设备互访。

不要把真实的 Tailscale 地址写进公开仓库。

## 四、安装 AstrBot 插件

安装前确认 AstrBot 正常运行，并知道 AstrBot 的数据目录。本文统一写作 `<astrbot-data>`。

也可以在 AstrBot 插件市场搜索 **Phone Control** 安装，或通过 GitHub 仓库地址安装。

### 4.1 从 GitHub ZIP 安装

1. 打开 <https://github.com/Tauru-t6/astrbot-phone-agent/releases>。
2. 下载最新 Release 的 Source code ZIP。
3. 解压后把目录重命名为 `astrbot_plugin_phone_agent`。
4. 复制到 `<astrbot-data>/plugins/astrbot_plugin_phone_agent`。

正确目录结构：

```text
<astrbot-data>/plugins/astrbot_plugin_phone_agent/
├── main.py
├── device_app.py
├── task_runner.py
├── care_scheduler.py
├── storage.py
├── http_transport.py
├── metadata.yaml
├── _conf_schema.json
├── pages/
│   └── phone-control/
│       └── index.html
└── README.zh-CN.md
```

安装或升级时复制完整插件目录。如果变成 `astrbot_plugin_phone_agent/astrbot-phone-agent-main/main.py`，说明多套了一层目录，AstrBot 不会正确加载。

### 4.2 使用 Git 安装（推荐）

```bash
cd <astrbot-data>/plugins
git clone https://github.com/Tauru-t6/astrbot-phone-agent.git astrbot_plugin_phone_agent
```

后续更新：

```bash
cd <astrbot-data>/plugins/astrbot_plugin_phone_agent
git pull --ff-only
```

插件本身不需要额外安装 Python 依赖。

### 4.3 重启并检查加载日志

如果 AstrBot 使用 systemd user service：

```bash
systemctl --user restart astrbot.service
systemctl --user --no-pager status astrbot.service
journalctl --user -u astrbot.service -n 100 --no-pager
```

Docker、面板或手动命令启动的，用对应方式重启 AstrBot。

`systemctl --user` 必须由拥有 AstrBot 的用户执行。如果服务名不是 `astrbot.service`，先用 `systemctl --user list-units --type=service` 查找。出现 “Failed to connect to bus” 时检查用户服务会话。需要退出 SSH 后继续运行时，由管理员为该用户启用 linger。

加载成功时，日志中会出现插件名和已注册的工具，例如 `phone_action`、`phone_reminder`。具体日志格式随 AstrBot 版本变化。可选工具由各自的 `enable_*` 开关决定是否可用，即使宿主显示发现了某个工具，也要先开启对应功能。

### 4.4 Windows 部署

插件是纯 Python，Windows 上可以直接运行 AstrBot。插件目录在 `<astrbot-data>\plugins\astrbot_plugin_phone_agent`。Relay 和 xiaomi-sync 自带的 `.service` 模板不适用于 Windows，需要改用计划任务或 NSSM，并用环境变量传参数。ADB 诊断需要 `adb.exe` 在 `PATH` 中。

## 五、配置插件

可以在 AstrBot 原生插件配置页或 Phone Control 面板中填写。先只填必需的三项：

```json
{
  "enabled": true,
  "control_backend": "app",
  "allowed_user_ids": "YOUR_ASTRBOT_USER_ID",
  "app_shared_token": "一串随机字符串"
}
```

- `control_backend`：保持默认的 `app`。`adb` 只用于诊断，不提供界面任务。
- `allowed_user_ids`：允许使用手机工具的聊天平台用户 ID，多个用逗号分隔。留空且未启用 `use_private_companion_auth` 时，手机工具拒绝所有人调用。
- `app_shared_token`：插件与手机 App 之间的共享令牌。用 `openssl rand -hex 32` 之类的办法生成一串随机值，不要使用易猜的内容。

用户 ID 是聊天平台传给 AstrBot 的发送者 ID。QQ OneBot 通常是 QQ 号，其他平台可能是 openid，可以在 AstrBot 收到消息的日志里找到。

### 5.1 常用配置

| 配置 | 用途与默认值 |
| --- | --- |
| `enabled` | 总开关，默认 `true` |
| `control_backend` | `app`（默认）或 `adb`（诊断） |
| `allowed_user_ids` | 聊天用户白名单，默认为空 |
| `use_private_companion_auth` | 白名单为空时复用 Private Companion 授权，默认 `false` |
| `app_shared_token` | 插件访问手机命令服务用的共享令牌，默认为空 |
| `app_direct_urls` | 逗号分隔的有序 App 地址列表，默认为空；填写的地址优先于 App 注册的地址 |
| `app_command_timeout_seconds` | 一条 App 命令的总等待时限，默认 200 秒，运行时限制在 10–300 秒 |
| `app_aliases_json` | 应用名到包名的映射，默认 `{}` |
| `group_allowed_tools` | 群聊中允许使用的工具，默认 `phone_action,phone_task_propose,phone_app_policy,phone_reminder`；健康、定位、通知、截屏、审计、观察类工具只在私聊可用 |
| `app_state_path` | 最近 100 条 App 时间线，默认 `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_app_state.json` |
| `reminders_path` | 提醒与幂等回执，默认 `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_reminders.json` |
| `policy_state_path` | 应用策略与恢复时间，默认 `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_policies.json` |
| `notification_path` | App 转发的通知，默认 `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_notifications.json` |
| `audit_log_path` | 操作元数据审计，默认 `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_audit.jsonl` |
| `screenshot_dir` | 截屏保存目录，默认为空（使用插件数据目录），只保留最新 20 张 |
| `task_runs_path` | 任务运行历史，默认为空（使用插件数据目录） |

相对路径统一解析到 AstrBot 的 `data/plugin_data/astrbot_plugin_phone_agent/` 下，只有绝对路径会写到其他位置。提醒、时间线、通知和任务文件可能含个人文本，不要提交到 Git。

`app_direct_urls` 只填写同一台个人版手机的备用地址，例如 `http://192.168.1.20:8260,http://100.64.1.20:8260`。Bot 版自行注册本机地址，默认端口为 `8261`。每台设备最多取前 8 个不重复的地址，建议把内网地址放在 Tailscale 地址之前。插件按顺序探测候选地址，直连与 Relay 共用同一个命令总超时。

## 六、连接手机

### 6.1 启动 Shizuku 并授权

1. 打开手机的开发者选项。
2. 按 Shizuku 页面提供的方法启动服务。Android 11 及以上通常可以用「无线调试」配对，也可以临时连接电脑启动。
3. 回到 Shizuku 首页，确认显示运行中。
4. 打开对应的 App（主力机上是个人版，Bot 机上是 Bot 版），触发一次需要 Shizuku 的功能，在弹窗中允许授权。
5. 在 Shizuku 的「已授权应用」中确认该 App 已被授权。

这里的无线调试只用于启动 Shizuku，不是服务器的控制链路。手机与服务器之间走 HTTP。

### 6.2 扫码配对（推荐）

扫码配对让每台手机拿到独立的、可随时撤销的设备凭据，面板登录令牌（Dashboard JWT）留在服务器上。需要先在插件配置中开启配对网关：

```json
{
  "enable_device_pairing": true,
  "pairing_bind_host": "100.64.0.10",
  "pairing_port": 8766,
  "pairing_public_url": "http://100.64.0.10:8766"
}
```

| 配置 | 用途与默认值 |
| --- | --- |
| `enable_device_pairing` | 启用一次性扫码配对网关，默认 `false` |
| `pairing_bind_host` | 网关监听地址，默认 `127.0.0.1`；建议填服务器的 Tailscale 地址 |
| `pairing_port` | 网关端口，默认 `8766` |
| `pairing_public_url` | 手机可访问的网关地址，默认为空，例如 `http://100.x.x.x:8766` |
| `pairing_upstream_url` | 网关转发到的本机插件地址，默认 `http://127.0.0.1:6185/api/plug/astrbot_plugin_phone_agent` |

步骤：

1. 确认手机能访问 `pairing_public_url`，端口未被占用，保存配置并重载插件。
2. 登录 AstrBot 面板，打开 Phone Control 面板的「扫码连接手机」，选择设备用途（`personal` 或 `bot`）并生成配对码。
3. 在对应 App 的配对入口扫码，或粘贴面板给出的完整配对内容。先核对服务器地址和设备用途，再确认。
4. 配对码 **120 秒有效，只能使用一次**，过期后重新生成。

公网地址必须使用 HTTPS；HTTP 配对只接受本机、局域网或 Tailscale 地址。网关绑定本机地址时，手机需要通过相应的代理访问，不能直接连接 `127.0.0.1`。

配对成功后，可以在面板中单独撤销某台设备。撤销后该设备的后续请求和任务步骤都会被拒绝，要继续使用需要重新配对。如果配对码已兑换但设备没有完成注册（例如响应丢失），在面板中对同一个设备 ID 重新生成配对码即可恢复。

换机或恢复出厂设置后，手机会以新的设备 ID 出现。先在设备列表里对旧设备点「移除」——撤销只会作废凭据，旧设备仍然占着主力机或 Bot 的位置——再用相同用途生成新的配对码。

### 6.3 手动填写（备用）

传统方式仍然可用。在 App 的「我的 → 服务器连接」中填写三项：

| 字段 | 填什么 |
| --- | --- |
| 插件地址 | `http://<你的服务器>:6185/api/plug/astrbot_plugin_phone_agent` |
| 插件令牌 | 登录 AstrBot 面板后得到的 Dashboard JWT |
| 手机共享 Token | 插件配置里的 `app_shared_token` |

插件地址填到 `astrbot_plugin_phone_agent` 为止，不要带 `/app/state` 之类的具体路径；使用了反向代理的，要带上代理的路径前缀。

App 0.6.0 起，每个令牌都记录它所属的服务器来源（协议、主机和端口）。更换服务器地址而没有填写新令牌时，App 会清空旧凭据，不会把旧令牌发往新地址。这是防止令牌泄露的设计，换地址后重新扫码或重填令牌即可。

### 6.4 按版本授予权限

两版 App 的功能不同，需要的权限也不同。

| 权限 | 个人版（主力机） | Bot 版（Bot 机） |
| --- | --- | --- |
| Shizuku | 夜间守护的暂停/恢复需要 | 界面任务需要 |
| 通知读取 | 查询通知（`phone_notifications`）需要 | 不需要 |
| 位置 | 查询位置（`phone_location`）需要 | 不需要 |
| 使用情况访问 | 查询使用时长（`phone_usage`）需要 | 可选 |
| Health Connect | 同步健康需要 | 不适用 |
| 后台运行 | 建议 | 建议 |
| 通知权限 | 本地提醒需要 | 可选 |

在 App 的状态页可以看到哪些能力不可用，按提示补齐对应权限。Shizuku 可用不代表系统已经授予定位或通知权限。

### 6.5 测试连接

在 App 中点击「测试已保存连接」，显示设备已连接即表示成功。随后在授权私聊中发送：

```text
看看手机电量
```

如果失败，先看「十一、故障排查」。最常见的三个原因是服务器地址写成了局域网地址、面板 JWT 过期，以及 Shizuku 没有启动。

## 七、打开 WebUI

1. 登录 AstrBot Dashboard。
2. 打开「插件」页面。
3. 找到 `astrbot_plugin_phone_agent`。
4. 打开插件 Pages 中的「Phone Control」。

面板提供：

- 后端连接状态与「测试连接」。App 模式检测手机的命令服务。
- `control_backend`、`allowed_user_ids`、App 共享令牌、App 直连地址和 Relay 配置。
- 「扫码连接手机」：按用途生成配对码，查看和撤销已配对设备。
- 手机概览、健康摘要、手机提醒（可创建和取消）、最近任务和操作记录。
- 按需应用策略：单个应用的限制与恢复、临时专注模式及其默认应用列表。
- 夜间守护开关与状态、一次性定位、百度地图 MCP 接入检查。
- 自主关怀状态。

面板使用 AstrBot Dashboard 的登录鉴权。令牌字段只显示「已配置」，不会回显；留空保存会保留原值。

如果页面提示「插件页面桥接不可用」，先确认安装目录中存在 `pages/phone-control/index.html`，再强制刷新浏览器（`Ctrl+F5`）。仍然失败时重启 AstrBot，并确认页面源码加载了 `/api/plugin/page/bridge-sdk.js`。

## 八、授权

`allowed_user_ids` 是聊天用户白名单。白名单为空且未启用 `use_private_companion_auth` 时，所有手机工具都拒绝调用，而不是允许所有人。

如果已经安装 Private Companion，可以改为复用它的授权：

```json
{
  "allowed_user_ids": "",
  "use_private_companion_auth": true
}
```

这是可选扩展，扩展不可用时按拒绝处理。插件不会修改 Private Companion 的人格、记忆或主动消息。详见 [Private Companion 授权扩展](extensions/private_companion_auth.md)。

Dashboard 由管理员登录鉴权。聊天白名单不能当作 Dashboard 的访问控制。

群聊中默认只有 `phone_action`、`phone_task_propose`、`phone_app_policy`、`phone_reminder` 可用，可用 `group_allowed_tools` 调整。健康、定位、通知、截屏、审计和观察类工具只在私聊中可用，群成员看不到这些数据。

## 九、操控与审批

任何会改变手机的动作，默认都要先经人批准。

1. **服务端提案**　使用 App 后端时，`phone_action` 面向个人版手机。暂停单个应用或默认列表时会返回 `awaiting_approval=true`，恢复可直接执行。打开应用、点击、输入等界面操作请通过 `phone_ui_task` 向 Bot 版提交提案。`allow_legacy_direct_phone_action` 仅适用于 ADB 诊断后端。
2. **范围审批**：界面任务绑定设备、单个应用、允许输入的原文、完成条件和步数上限。批准在 App 的「待你决定」或手机悬浮卡片中完成。模型只能选择页面上的节点，不能自造坐标或扩大范围。
3. **手机端确认**：截屏、读屏、点击、输入、定位等危险动作会在手机上弹窗确认，可以在「隐私与自动化」中逐项放行。默认只有截图免确认；连续执行界面任务还需要在 Bot 机上明确打开「读取界面节点」和「操作界面」两项免确认。

```text
你：帮我把抖音暂停
她：已在手机上发起待批准任务：暂停 com.ss.android.ugc.aweme.lite。回复「批准」执行，180 秒内有效。
你：批准
她：照做了（核验通过 1 步）。
```

提案在 `task_approval_ttl_seconds`（默认 180 秒）内有效，批准前手机不会有任何变化。停止、超时、观察过期，或者你正在使用手机（`user_active`）时，任务会停下并说明原因。取消会阻止后续步骤，但已经发出的动作可能仍会完成；结果未知时先检查手机，插件不会自动重放。

## 十、界面任务（可选）

界面任务让 Bot 机在一个应用内完成多步操作：读屏、选择一个动作、执行，然后重新读屏核验。它默认关闭，只在 Bot 机上执行。

需要同时满足：

- 开启 `enable_ui_tasks`、`enable_task_execute` 和 `enable_observe_tool`。
- 在 `ui_task_allowed_packages` 中列出允许操作的应用包名。默认值是 `tv.danmaku.bili,com.android.chrome,com.android.settings,com.tencent.mobileqq`。
- Bot 机上启动 Shizuku 并授权。需要输入文字时，在系统输入法设置中手动启用 **Phone Control 输入**（不要求设为默认键盘）。
- 手机已解锁、屏幕亮起，目标应用已安装。首次登录、验证码和权限弹窗请先手动处理。

| 配置 | 用途与默认值 |
| --- | --- |
| `enable_ui_tasks` | 界面任务总开关，默认 `false` |
| `enable_task_execute` | 执行已批准的任务，默认 `false` |
| `enable_observe_tool` | `phone_observe` 与读屏，默认 `false` |
| `ui_task_allowed_packages` | 允许界面任务操作的应用，默认见上文 |
| `ui_task_max_steps` | 每次任务的最多动作数（含打开应用），默认 8，范围 1–12 |
| `ui_task_provider_id` | 界面决策使用的模型提供商 ID，默认为空（沿用任务规划模型或当前会话模型） |
| `task_execute_allowed_actions` | 固定任务执行器可运行的写动作，默认 `suspend_app,unsuspend_app`；聊天中发起的固定任务只在主力机上执行，因此实际可用的是主力机允许的暂停/恢复类动作，打开应用、点击、输入等请对 Bot 机发起界面任务 |
| `task_step_timeout_seconds` | 单步超时，默认 20 秒；超时的步骤记为未知，不会重发 |
| `task_run_timeout_seconds` | 单次任务的总时限，默认 90 秒 |
| `task_require_user_idle` | 手机正在使用时拒绝执行，默认 `true` |
| `task_approval_ttl_seconds` | 提案等待批准的时间，默认 180 秒 |
| `enable_ui_vision` | 允许任务申请截图和本地 OCR 辅助，默认 `false` |

发起方式是在聊天中说明目标，模型会调用 `phone_ui_task` 生成提案：

```text
在 Bot 手机的 B 站搜索 Kotlin 入门，把前三个标题发给我
```

收到提案后，核对设备、应用、允许输入的文字、完成条件和步数上限，在发起者的私聊或 Bot 机的审批界面确认。扫码配对的个人版凭据只能审批本机任务。结果只回传你选定的字段（标题必选，作者、时长、链接可为空），1–10 条，全部来自重新读屏核验过的页面内容。

限制：

- 界面任务不保证在每个应用上都能完成。游戏、自绘控件和页面结构变化都可能导致任务停下。
- 发送、发布、评论、登录、支付、删除和权限授予等敏感步骤会交还给你手动处理。
- 模型收到的是当前页面的节点文字。截图与 OCR 辅助需要另外开启 `enable_ui_vision`，并在任务中明确同意。
- 任务收藏、接手续跑和 Bot 日程是可选功能，分别需要重新批准或单独开启 `enable_task_routines`。

配置、完成判定和排障详见 [界面任务与双设备](docs/UI_TASKS.md)。

## 十一、故障排查

### 401 或 403

先区分四种凭据，它们不能互换：手机共享 Token（`app_shared_token`）、Relay Token（`relay_token`）、Dashboard 令牌（面板登录后的 JWT）、聊天平台使用的 OpenAPI Key。再确认 `allowed_user_ids` 包含当前用户。

### 换了服务器地址后连不上

App 0.6.0 的凭据绑定服务器来源。更换地址后令牌留空时，App 会清空旧凭据。重新扫码或重填令牌即可，这是防止令牌泄露的设计。

### 主力机不能截屏、点击或读屏

这是预期行为。主力机只负责感知、提醒和夜间守护，控制类操作请对 Bot 机发起。此时插件返回 `personal_action_not_allowed`。

### 手机离线

App 状态同步成功不代表服务器能反向连接手机。检查 App 的命令服务是否启动、局域网或 Tailscale 路由、手机的后台运行策略，并在面板中点击「测试连接」。面板里的状态是插件保存的快照，不会主动探测手机。

### 手机重启后 Shizuku 不可用

按 Shizuku 页面的提示重新启动服务，并确认对应 App 的授权仍然存在。

### 扫码配对失败

确认配对码仍在 120 秒内且未使用过，手机能访问 `pairing_public_url`，端口未被占用。公网地址必须使用 HTTPS。

### 任务停在等待批准，或提示 `user_active`

在 App 的「待你决定」或悬浮卡片中批准。提示 `user_active` 时，先解锁并停止操作手机，再重新发起。

### 界面任务失败或需要接手

检查 Bot 机的 Shizuku、输入法和「读取界面节点」「操作界面」两项免确认是否已开启，并确认目标应用在 `ui_task_allowed_packages` 中。先查看手机上的实际状态，再决定是否重新发起，插件不会自动重放结果未知的动作。

### 提醒没有按时到达

提醒由服务器计时并投递，不是系统闹钟，手机离线、后台限制或通知权限缺失都会让它延后。核对手机的通知权限、App 是否在同步，以及聊天平台是否正常。手机离线期间到期的提醒可能延后显示。

### 健康数据显示过期、未配置或没有同步记录

先核对 `health_data_source` 和返回的 `source`。使用 Health Connect 时，检查 App 的健康权限、同步开关和最近一次上传；使用 SQLite 时，检查 `health_db_path` 是否可读，以及同步任务是否在运行。超过 180 分钟的数据会标为过期。

### 日志里出现旧的 ADB 端口

确认 `control_backend` 是 `app`，清空 `adb_serial`，然后新建一个对话。旧对话的上下文可能还记着以前的 ADB 地址。

## 十二、提醒、通知与定位

### 提醒

开启 `enable_reminder_tools` 后，可以用 `phone_reminder` 添加、查看和取消提醒：

```text
30 分钟后提醒我喝水
看看还没到期的提醒
取消刚才那条提醒
```

提醒由服务器计时，到期后发回创建它的聊天会话。分钟数范围是 1–10080。提醒与回执保存在 `reminders_path`。服务器重启后，24 小时内逾期的提醒会补发，更早的只记为过期。

App 也可以直接创建本地提醒，到期时由 App 弹出本地通知。App 创建的提醒不会发到 QQ。

提醒不是精确闹钟，投递时间受服务器运行状态和聊天平台影响。

### 通知

个人版 App 开启通知读取权限后，插件开启 `enable_notification_tool`，就可以用 `phone_notifications` 查询手机收到的通知：

```text
有人找我吗
```

通知保存在 `notification_path`，包含通知正文，注意保护该文件。Bot 版没有通知读取功能。

### 定位

开启 `enable_location_tool` 后，`phone_location` 按需读取一次位置，不会在后台追踪，也不保存坐标。高精度定位和地址查询需要额外确认，手机端另有确认弹窗。

App 返回 WGS84 坐标，并报告采集时间、精度和是否为模拟位置。插件不按地理位置推测或转换坐标。地址查询（`include_address`）在当前的 App 定位实现中返回 `not_supported`。

百度地图 MCP 需要百度地图要求的 BD09LL 坐标。面板中的「百度地图 MCP 接入」只检查已注册的 MCP 工具，不采集或发送手机坐标。详见 [百度地图 MCP 对接说明](docs/BAIDU_MAP_MCP.md)。

## 十三、应用管控与夜间守护

### 按需应用策略

开启 `enable_policy_tools` 后：

- `phone_app_policy` 暂停或恢复单个应用，可以指定多少分钟后自动恢复。暂停操作会生成待批准的提案，恢复操作直接执行。
- `phone_sleep_mode` 临时限制一组视频应用，可指定 `packages` 与 `exempt`，持续 5–1440 分钟，默认 480 分钟。

```text
别让我刷视频两小时
解除视频限制
禁用抖音极速版 30 分钟
恢复抖音极速版
```

`sleep_guard_packages` 和 `sleep_guard_exempt_apps` 是 `phone_sleep_mode` 的默认目标与豁免列表，默认都为空。系统设置、SystemUI 和 Phone Control 自身的包名受保护，不能被暂停。策略状态保存在 `policy_state_path`，到期后会尝试自动恢复；手机离线时可能恢复失败，插件不会持续重试。

这些策略只在你要求时执行，不是持续监控。

### 夜间守护（可选）

夜间守护在设定的时间段内观察主力机的前台应用。如果深夜连续检测到目标视频应用，会先在私聊中发出一次警告；经过宽限期后仍在观看，就暂停该应用，并在设定时间后自动恢复。

| 配置 | 用途与默认值 |
| --- | --- |
| `enable_night_guard` | 启用夜间守护，默认 `false` |
| `night_guard_dry_run` | 演练模式：只观察、记录和警告，不暂停应用，默认 `true` |
| `night_guard_start` / `night_guard_end` | 时间段，默认 `00:30` 到 `08:00`；开始晚于结束表示跨午夜 |
| `night_guard_check_interval_seconds` | 检查间隔，默认 300 秒，范围 60–3600 |
| `night_guard_status_max_age_seconds` | 心跳超过这个时间视为过期，默认 90 秒，范围 30–600 |
| `night_guard_grace_minutes` | 警告到复查之间的分钟数，默认 10，范围 1–120 |
| `night_guard_suspend_minutes` | 暂停多久后自动恢复，默认 30 分钟，范围 5–480；0 表示到时间段结束时恢复 |
| `night_guard_consecutive_hits` | 发出警告前需要的连续检测次数，默认 2，范围 1–10 |
| `night_guard_max_enforcements_per_night` | 每人每晚最多暂停次数，默认 2，范围 1–10 |
| `night_guard_warning_cooldown_minutes` | 你恢复应用后的安静时间，默认 60 分钟，范围 5–1440 |
| `night_guard_packages` | 监控的视频应用，留空时使用内置列表 |
| `night_guard_exempt_packages` | 夜间守护不触碰的应用，默认为空 |
| `night_guard_private_only` | 只向私聊发送提醒，默认 `true` |
| `night_guard_warning_llm` | 让聊天模型改写警告措辞，默认 `true` |
| `night_guard_warning_llm_timeout_seconds` | 改写超时后使用固定模板，默认 10 秒，范围 3–30 |

开启夜间守护需要同时开启 `enable_policy_tools`。建议先保持 `night_guard_dry_run=true` 观察一两晚日志，确认警告正常后再关闭演练模式。

0.12 的两处保护：警告没有成功送达时不会开始宽限倒计时；真正暂停之前必须拿到晚于宽限截止时间的新心跳，缓存中的旧心跳不算数。夜间守护依赖主力机的 Shizuku，Shizuku 重启、手机离线或厂商限制都会影响执行。

## 十四、健康数据（可选）

健康查询与手机控制是相互独立的链路。开启 `enable_health_tools` 后，`phone_health` 按 `health_data_source` 选择一个来源，同一次查询不会把两个来源的数据相加。

`health_data_source` 的取值：

- `auto`（默认）：手机上的健康快照新鲜时优先使用，否则回退到 SQLite。
- `health_connect`：只使用手机快照。
- `health_db`：只使用 SQLite。

### Health Connect（推荐，仅个人版）

1. 在 Health Connect 中选定实际写入记录的健康应用，并确认它的包名。国区小米运动健康默认隐藏了 Health Connect 入口，需要自行解决写入问题。
2. 打开个人版 App 的「我的 → Health Connect」，填入该应用的包名，授予读取权限并开启同步。
3. App 大约每 15 分钟按日上传步数、睡眠、心率、血氧和热量，缺失的数据不会补零。

目前只在 `com.mi.health` 上完成过真机验证。摘要可能交给你配置的模型服务处理。

### xiaomi-sync / SQLite（后备）

在没有 Health Connect 可用时，可以在服务器上部署 [xiaomi-health-sync](https://github.com/ridd1ot/xiaomi-health-sync)：

1. 按上游说明安装并完成小米账号登录，先手动同步一次，确认生成了 `data/health.db`。
2. 使用 [`deploy/xiaomi-sync`](deploy/xiaomi-sync) 中的脚本和定时任务模板，每 30 分钟同步一次。
3. 把 `health.db` 的路径填入 `health_db_path`（也可以填包含该文件的目录）。

插件只读这个数据库，不会把小米 Token 上传到聊天平台。详细步骤见 [`deploy/xiaomi-sync/README.md`](deploy/xiaomi-sync/README.md)。

### 判断数据是否新鲜

- 快照超过 180 分钟，或者 SQLite 最近一次同步失败、没有同步记录，都会标为过期（`stale`）。
- `available=true` 只表示有可查询的数据，不代表数据是新鲜的。
- 某天没有数据时可能返回最近可用的一天，回答「今天」的问题时要核对返回的日期。

```text
今天走了多少步
昨晚睡了多久
最近心率和血氧怎么样
```

详见 [Health Connect 接入与数据使用](docs/HEALTH_CONNECT.md)。

## 十五、Private Companion 扩展

`companion-context` 是一个独立的可选插件，默认关闭。需要单独安装：

```bash
cd "$HOME/data/plugins"
cp -R astrbot_plugin_phone_agent/companion-context astrbot_plugin_phone_companion_context
```

数据目录不在 `$HOME/data` 时，请替换路径。安装后在它自己的配置中开启 `relationship_mode_enabled`，填写独立的 `allowed_user_ids`，并满足私聊检查。主插件侧可以用 `enable_autonomy_scheduler`（默认 `true`）让它定时评估是否需要主动关怀，`autonomy_check_interval_seconds`（默认 300 秒）控制间隔；只有存在新鲜的手机心跳和已记录的私聊会话时才会评估。

手机状态摘要来自主力机的新鲜心跳，只包含前台包名、粗粒度的活动类别和电量，不包含屏幕原文、联系人或消息内容。健康摘要遵循主插件的 `health_data_source`。0.12 起，每轮评估前都会复核主插件的开关和当前白名单，主插件关闭后不再调用桥接。

主动关怀本身默认关闭，由桥接插件自己的配置控制。桥接不会执行手机动作，也不会授予手机权限。详见 [7.x 适配与自主决策](docs/PRIVATE_COMPANION_719_ADAPTATION.md)。

## 十六、ADB 诊断后端

`control_backend=adb` 只用于诊断，不是正常的使用方式。它需要服务器上能运行 `adb`，并配置 `adb_path`（默认 `adb`）、`adb_serial`（默认为空）和 `command_timeout_seconds`（默认 20 秒）。`adb_full_port_scan`（默认 `true`）控制在恢复可选的 ADB 诊断时是否扫描全部 TCP 端口。

界面任务、`phone_observe`、`phone_usage`、`phone_location` 和 `phone_screenshot` 都要求 `control_backend=app`，在 ADB 后端下不可用。日常使用请保持 `app`。

## 十七、Relay 兜底部署

Relay 是一个需要自己托管的任务队列，源码在 [`deploy/relay/relay_server.py`](deploy/relay/relay_server.py)，只依赖 Python 标准库。当服务器无法直接连接手机时，插件把命令放进队列，由手机轮询领取并回传结果。Relay 不执行手机动作。

| 接口 | 用途 |
| --- | --- |
| `GET /health` | 健康检查，返回 `service=phone-agent-relay` 等信息 |
| `POST /task` | 插件入队；支持 `idempotency_key` 去重 |
| `GET /poll` | 手机领取任务；Bot 版使用 `targeted_only=true` 只领取发给本设备的任务 |
| `POST /renew` | 延长租约 |
| `POST /result` | 手机回传结果；同一设备重复提交会幂等成功 |

### 部署步骤一：建立服务目录和环境文件

```bash
mkdir -p "$HOME/phone-agent-relay" "$HOME/data" "$HOME/.config/phone-agent-relay"
cp deploy/relay/relay_server.py "$HOME/phone-agent-relay/"
chmod 700 "$HOME/.config/phone-agent-relay"
```

在 `~/.config/phone-agent-relay/relay.env` 中保存配置，替换占位 Token：

```dotenv
RELAY_TOKEN=REPLACE_WITH_A_RANDOM_LONG_TOKEN
RELAY_HOST=127.0.0.1
RELAY_PORT=8791
RELAY_REQUIRE_DEVICE_ID=0
RELAY_RATE_LIMIT=120
RELAY_TASK_RATE_LIMIT=30
```

Token 可以用 `openssl rand -hex 32` 生成。然后执行：

```bash
chmod 600 "$HOME/.config/phone-agent-relay/relay.env"
mkdir -p "$HOME/.config/systemd/user"
```

### 部署步骤二：systemd user 服务

在 `~/.config/systemd/user/phone-agent-relay.service` 中保存：

```ini
[Unit]
Description=Phone Agent relay queue
After=network.target

[Service]
Type=simple
EnvironmentFile=%h/.config/phone-agent-relay/relay.env
Environment=RELAY_STATE=%h/data/phone_agent_relay_state.json
ExecStart=/usr/bin/python3 %h/phone-agent-relay/relay_server.py
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true

[Install]
WantedBy=default.target
```

启动：

```bash
systemctl --user daemon-reload
systemctl --user enable --now phone-agent-relay.service
systemctl --user --no-pager status phone-agent-relay.service
journalctl --user -u phone-agent-relay.service -n 60 --no-pager
```

系统级部署可用 [phone-agent-relay.service](deploy/relay/phone-agent-relay.service)。将脚本安装到 `/opt/phone-agent-relay/relay_server.py`，把上面的环境配置保存到仅 root 可读的 `/etc/phone-agent-relay.env`（0600）。systemd 用动态用户运行服务，管理 `/var/lib/phone-agent-relay/`。迁移时先停止旧服务并备份原状态文件，将队列迁入 `relay_state.json` 并核实新服务可读写后再切换入口。

退出 SSH 后要继续运行，可由管理员为该用户启用 linger。注意区分 `systemctl --user` 和系统级的 `sudo systemctl`。

### 部署步骤三：HTTPS 反向代理

Relay 默认只监听 `127.0.0.1:8791`。用 Nginx 或 Caddy 对外提供 HTTPS，不要把无加密的端口直接暴露到公网。Caddy 示例：

```caddy
relay.example {
    reverse_proxy 127.0.0.1:8791
}
```

替换成自己的域名并配置 DNS、证书和防火墙。反向代理需要透传 `Authorization` 和 `X-Relay-Device-ID`，不要缓存响应。挂载在子路径（如 `/phone-relay`）时，要正确剥离前缀。

验证：

```bash
read -rsp "Relay Token: " PHONE_RELAY_TOKEN; echo
curl --max-time 10 -H "Authorization: Bearer $PHONE_RELAY_TOKEN" \
  "https://relay.example/health"
unset PHONE_RELAY_TOKEN
```

预期返回 `success=true` 和 `service=phone-agent-relay`。401 检查 Token；404 检查反代路径；TLS 失败检查域名和证书。

### 部署步骤四：手机消费端

在 App 的设置中填写同一个 Relay 地址和 Token。App 会轮询队列、领取发给本设备的命令、调用本机的命令执行器并回传结果。轮询受 Android 版本和省电策略影响，不保证及时。

### 部署步骤五：插件配置

```json
{
  "relay_base_url": "https://relay.example",
  "relay_token": "与 Relay 服务和手机一致的 Token"
}
```

直连地址仍然是首选。插件先尝试直连，传输失败时才把命令放进 Relay；手机明确拒绝的结果不会再入队。

### 租约、隔离、容量和时效

| 项目 | 当前默认或行为 |
| --- | --- |
| 领取租约 | 5 分钟，可用 `POST /renew` 续租；超时未完成的任务会重新进入可领取队列 |
| 状态存储 | `RELAY_STATE` 指定的 JSON 文件，保存队列和回传结果 |
| 待处理容量 | 最多 64 个任务 |
| 任务与结果保留 | 24 小时 |
| HTTP 请求体 | 最大 4 MiB，超出返回 413 |
| 普通请求限流 | `RELAY_RATE_LIMIT=120`，每 60 秒 |
| 创建任务限流 | `RELAY_TASK_RATE_LIMIT=30`，每 60 秒 |
| 过期命令 | 入队超过 1800 秒（`RELAY_STALE_SECONDS`）的待处理命令不再投递 |
| 落盘 | 入队、领取、完成都先写入磁盘再更新内存；写盘失败返回 503，不会产生幽灵任务 |

开启 `RELAY_REQUIRE_DEVICE_ID=1` 时，手机在 `/poll`、`/renew`、`/result` 中都要带同一个 `X-Relay-Device-ID`。它校验的是**领取后的任务归属**，防止其他设备续租或回传结果。

App 的命令带有 `created_at` 和 `deadline`，过期后手机会拒绝执行。如果手机很久之后才轮询到，命令可能早已过期。等待超时不等于手机没有执行，重试之前先核实实际结果。

## 十八、可用工具

| 工具 | 用途 | 开关 |
| --- | --- | --- |
| `phone_action` | 个人版感知、发起待批准的应用暂停、直接解除限制 | 无（常驻） |
| `phone_task_propose` | 规划一个多步骤的固定任务，生成待批准的提案 | `enable_task_execute` |
| `phone_ui_task` | 为 Bot 机生成一个界面任务提案 | `enable_ui_tasks`、`enable_task_execute`、`enable_observe_tool` |
| `phone_task_status` | 查询某个任务的进度和已核验的结果 | 无（常驻） |
| `phone_saved_task` | 列出收藏的任务，或带参数生成新的提案 | 无（常驻） |
| `phone_observe` | 读取前台应用、电量等状态 | `enable_observe_tool` |
| `phone_usage` | 查询应用使用时长 | `enable_usage_tool` |
| `phone_reminder` | 添加、查看和取消提醒 | `enable_reminder_tools` |
| `phone_notifications` | 查询手机转发的通知 | `enable_notification_tool` |
| `phone_screenshot` | 截屏并发送到当前会话（Bot 机） | `enable_screenshot_tool` |
| `phone_location` | 按需读取一次位置 | `enable_location_tool` |
| `phone_app_policy` | 暂停或恢复单个应用 | `enable_policy_tools` |
| `phone_sleep_mode` | 临时限制视频应用 | `enable_policy_tools` |
| `phone_health` | 查询健康数据 | `enable_health_tools` |
| `phone_audit` | 查询操作元数据，不含令牌和消息正文 | `enable_audit_tool` |

通过 `phone_task_propose` 与 `phone_saved_task` 在聊天中发起的固定任务，执行目标是主力机，批准时会检查每一步：只有主力机允许的动作才能执行，可用的写动作同时受 `task_execute_allowed_actions` 限制。需要 Bot 机打开应用或操作界面时，请使用 `phone_ui_task`。

## 十九、安全说明

- 只在 Tailscale 或可信内网中开放手机 App 的命令服务；公网 Relay 必须使用 HTTPS。
- 不要提交手机共享 Token、Relay Token、小米 Token、SSH 密码或服务器配置。
- 使用 `allowed_user_ids` 限制可以控制手机的用户。
- 本插件不接受任意 shell 命令，App 只执行固定的命令集合。
- 主力机不执行远程操控，控制类操作只在 Bot 机上进行。
- 定位不是后台功能，只在明确请求或任务需要时读取。
- Android 可能显示「由 Shell 管理」，这是系统对 `pm suspend` 来源的标记，插件无法修改。

## 使用过的项目

- [AstrBot](https://github.com/AstrBotDevs/AstrBot)
- [Shizuku](https://github.com/RikkaApps/Shizuku)
- [Tailscale](https://github.com/tailscale/tailscale)
- [xiaomi-health-sync](https://github.com/ridd1ot/xiaomi-health-sync)
- [mi_fitness_data_bridge](https://github.com/shkyyy18/mi_fitness_data_bridge)
- [mi_fitness](https://pypi.org/project/mi-fitness/)

更多仓库内文档：

- [Private Companion 授权扩展](extensions/private_companion_auth.md)
- [主动上下文插件源码和配置](companion-context)
- [xiaomi-sync 包装脚本和服务模板](deploy/xiaomi-sync)
- [Relay 服务和模板](deploy/relay)
- [App API v3](docs/APP_API_V2.md)
- [界面任务与双设备](docs/UI_TASKS.md)
- [更新日志](CHANGELOG.md)

## 许可证

本仓库自有代码采用 [MIT License](LICENSE)。第三方依赖和可选联动插件保留各自许可；不对 Private Companion 上游代码及服务器本地修改重新授权。
