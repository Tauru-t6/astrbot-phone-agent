# Phone Control · AstrBot Phone Control Plugin

[Project home](README.md) · [中文教程](README.zh-CN.md) · [UI tasks and two devices](docs/UI_TASKS.md) · [Changelog](CHANGELOG.md) · [0.12 upgrade notes](docs/RELEASE_0_12.md) · [App API v3](docs/APP_API_V2.md)

Let AstrBot learn about and control an Android phone through chat. Plugin version **0.12.2**, with Android App **0.6.2**, which ships as two packages:

- **Personal (Phone Control)**: installed on your main phone. It handles sensing, reminders and the night guard. It reports battery, foreground app and usage time, syncs Health Connect data, forwards notifications, creates reminders, and warns, suspends and restores apps when you watch videos late at night. **It does not accept remote control**: no screenshots, screen reading, taps, swipes or typing, and no UI automation.
- **Bot (Phone Control Bot)**: installed on a phone dedicated to the Bot. It is the only device that executes remote control and approved UI tasks: opening apps, tapping nodes, typing approved text, scrolling and going back.

The two packages have separate package names and can be installed side by side. The split exists because a main phone holds chat history, payments and health data and should not also expose a remote-control surface. Automation that acts on the screen runs on a separate device, so a mistake there does not affect your main phone.

`control_backend` has two values only: `app` (the default and the only product mode) and `adb` (diagnostics only). The legacy values `phone_buddy`, `native_app` and `own_frontend` are treated as `app`, and any other unrecognised value also falls back to `app`. When upgrading from 0.11 or earlier, an old backend value left in the configuration is likewise treated as `app`, so no extra migration is needed.

Android App: [AstrBot Phone Agent App](https://github.com/Tauru-t6/astrbot-phone-agent-app).

## What each phone can do

| Capability | Main phone (Personal) | Bot phone (Bot) |
| --- | --- | --- |
| Status, battery, foreground app, usage | Yes | Yes |
| Health Connect sync, notification forwarding, local reminders | Yes | No (the Bot build has no health SDK or notification access) |
| Night guard (warn, suspend and restore video apps) | Yes | No |
| Chat reminders (delivered back to the original conversation) | Yes | No |
| Fixed actions (`phone_action`) | Sensing and suspend/restore only | Not through this tool; uses UI tasks |
| UI tasks (observe, choose, execute, verify) | Request and approve through chat | Approve local tasks and execute them |
| Screenshot, screen reading, tap, swipe, input | Rejected on the phone and on the server | Yes (dangerous actions need on-device confirmation) |
| Saved tasks, resumed runs, Bot schedules | QR credentials are device-scoped | Manage and execute tasks on this device |
| QR pairing and device self-check | Yes | Yes |

## 1. Architecture

```text
Chat platform -> AstrBot -> astrbot_plugin_phone_agent
                         |-- Main phone (Personal): status/health/notifications/reminders + night guard
                         \-- Bot phone (Bot): approved UI tasks
                               \-- direct connection failed -> Relay -> phone polls

Xiaomi Fitness -> Health Connect -> Personal App -> health snapshot --+
               \-> standalone xiaomi-sync -> SQLite ------------------+-- phone_health (one source at a time)
```

Chat happens in QQ or another AstrBot conversation. The App only handles the device side. Phone control, chat and health sync are three separate paths; health queries do not need the server to keep an ADB connection.

Each phone registers separately, and the plugin stores registration, status and task routing per device. If the Bot phone is offline, the plugin never falls back to the main phone.

## 2. Prerequisites

- The core plugin requires AstrBot 4.22+. The dedicated Phone Control page requires AstrBot 4.25+.
- The Personal build on your main phone, the Bot build on the Bot's phone, and Shizuku on both.
- Phones and server that can reach each other over a trusted LAN or the same Tailscale tailnet. A Relay can be deployed as a fallback (see “Relay fallback deployment”).
- Shizuku started on each phone and authorized for the matching App. On the main phone, Shizuku is needed only for night-guard suspend/restore; nothing else there requires it.

Phones may use Wi-Fi or mobile data. Shizuku normally has to be started again after a phone reboot.

## 3. Configure Tailscale

Use Tailscale when the server and the phones are not on the same LAN. Work in the order server, phone, connectivity test.

### 3.1 Install on the server

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Complete the browser authorization, then run:

```bash
tailscale status
tailscale ip -4
```

The server should appear in the device list with a `100.x.y.z` address.

### 3.2 Install on the phone

1. Install Tailscale on the phone.
2. Sign in with the same account or tailnet as the server.
3. Turn on the Tailscale VPN.
4. Allow Tailscale to run in the background in the system battery settings, or it may disconnect when the screen locks or mobile data is in use.
5. Note the phone's `100.x.y.z` address.

### 3.3 Verify connectivity

From the server:

```bash
tailscale ping PHONE_TAILSCALE_IP
```

Seeing `pong from ...` means the path works. If only the phone can reach the server, check whether Tailscale is running on the phone, whether battery savings paused the VPN, and whether the tailnet ACL allows the two devices to reach each other.

Never put a real Tailscale address in a public repository.

## 4. Install the AstrBot plugin

Before installing, confirm AstrBot is running and that you know its data directory, written as `<astrbot-data>` below.

You can also install **Phone Control** from the AstrBot plugin market, or from the GitHub repository address.

### 4.1 Install from a GitHub ZIP

1. Open <https://github.com/Tauru-t6/astrbot-phone-agent/releases>.
2. Download the Source code ZIP of the latest release.
3. Rename the extracted directory to `astrbot_plugin_phone_agent`.
4. Copy it to `<astrbot-data>/plugins/astrbot_plugin_phone_agent`.

The correct layout is:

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
└── README.en.md
```

Copy the whole plugin directory when installing or upgrading. A path such as `astrbot_plugin_phone_agent/astrbot-phone-agent-main/main.py` means an extra directory level, and AstrBot will not load the plugin correctly.

### 4.2 Install with Git (recommended)

```bash
cd <astrbot-data>/plugins
git clone https://github.com/Tauru-t6/astrbot-phone-agent.git astrbot_plugin_phone_agent
```

To update later:

```bash
cd <astrbot-data>/plugins/astrbot_plugin_phone_agent
git pull --ff-only
```

The plugin needs no additional Python dependencies.

### 4.3 Restart and check the logs

For an AstrBot systemd user service:

```bash
systemctl --user restart astrbot.service
systemctl --user --no-pager status astrbot.service
journalctl --user -u astrbot.service -n 100 --no-pager
```

For Docker, a hosting panel or manual startup, restart AstrBot the matching way.

`systemctl --user` must be run as the user that owns AstrBot. If your unit has a different name, find it with `systemctl --user list-units --type=service`. If you see “Failed to connect to bus”, check the user service session. To keep it running after you disconnect over SSH, have an administrator enable linger for that user.

When loading succeeds, the log shows the plugin name and the registered tools, for example `phone_action` and `phone_reminder`. The exact log format varies between AstrBot versions. Optional tools are governed by their `enable_*` switches; even if the host reports that a tool was discovered, its feature still has to be turned on.

### 4.4 Windows

The plugin is pure Python and AstrBot runs on Windows directly. The plugin directory is `<astrbot-data>\plugins\astrbot_plugin_phone_agent`. The `.service` templates bundled with Relay and xiaomi-sync do not apply on Windows; use Task Scheduler or NSSM instead and pass settings through environment variables. ADB diagnostics need `adb.exe` on the `PATH`.

## 5. Configure the plugin

You can use AstrBot's native plugin configuration page or the Phone Control dashboard. Start with the three required values:

```json
{
  "enabled": true,
  "control_backend": "app",
  "allowed_user_ids": "YOUR_ASTRBOT_USER_ID",
  "app_shared_token": "a random string"
}
```

- `control_backend`: keep the default `app`. `adb` is for diagnostics only and does not provide UI tasks.
- `allowed_user_ids`: the chat platform user IDs allowed to use the phone tools, separated by commas. If it is empty and `use_private_companion_auth` is off, the phone tools reject everyone.
- `app_shared_token`: the shared secret between the plugin and the phone App. Generate a random value, for example with `openssl rand -hex 32`, and do not use anything easy to guess.

The user ID is the sender ID that the chat platform passes to AstrBot. For QQ OneBot it is normally the QQ number; other platforms may use an openid. You can find it in AstrBot's receive logs.

### 5.1 Common settings

| Setting | Purpose and default |
| --- | --- |
| `enabled` | Master switch, default `true` |
| `control_backend` | `app` (default) or `adb` (diagnostics) |
| `allowed_user_ids` | Chat user allowlist, empty by default |
| `use_private_companion_auth` | Reuse Private Companion authorization when the allowlist is empty, default `false` |
| `app_shared_token` | Shared secret for reaching the phone command service, empty by default |
| `app_direct_urls` | Comma-separated ordered list of App endpoints, empty by default; configured endpoints take precedence over the addresses the App registers |
| `app_command_timeout_seconds` | Total wait for one App command, default 200 seconds, clamped to 10–300 at runtime |
| `app_aliases_json` | Map of app names to package names, default `{}` |
| `group_allowed_tools` | Tools allowed in group chats, default `phone_action,phone_task_propose,phone_app_policy,phone_reminder`; health, location, notification, screenshot, audit and observation tools are private-chat only |
| `app_state_path` | Latest 100 App timeline events, default `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_app_state.json` |
| `reminders_path` | Reminders and idempotency receipts, default `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_reminders.json` |
| `policy_state_path` | App policies and restore times, default `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_policies.json` |
| `notification_path` | Notifications forwarded by the App, default `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_notifications.json` |
| `audit_log_path` | Action metadata audit, default `data/plugin_data/astrbot_plugin_phone_agent/phone_agent_audit.jsonl` |
| `screenshot_dir` | Where screenshots are kept, empty by default (the plugin data directory); the newest 20 files are kept |
| `task_runs_path` | Task run history, empty by default (the plugin data directory) |

Relative paths are resolved below AstrBot's `data/plugin_data/astrbot_plugin_phone_agent/`; only absolute paths are written elsewhere. Reminder, timeline, notification and task files can contain personal text. Do not commit them to Git.

Set `app_direct_urls` to alternate addresses of the same personal phone, such as `http://192.168.1.20:8260,http://100.64.1.20:8260`. The Bot app registers its own addresses on port `8261` by default. Each device uses up to eight unique addresses in order. Put LAN before Tailscale. Direct attempts and Relay share a single timeout budget.

## 6. Connect the phones

### 6.1 Start Shizuku and grant access

1. Enable Developer options on the phone.
2. Start Shizuku using one of the methods shown in the Shizuku app. Android 11 and newer can usually pair through Wireless debugging; a temporary computer connection also works.
3. Return to the Shizuku home screen and confirm that it shows as running.
4. Open the matching App (Personal on the main phone, Bot on the Bot phone), trigger a feature that needs Shizuku and allow the permission request.
5. In Shizuku's authorized apps list, confirm that the App is listed.

Wireless debugging is only a way to start Shizuku. It is not the server's control path; the phone and server communicate over HTTP.

### 6.2 QR pairing (recommended)

QR pairing gives each phone its own revocable device credential and keeps the dashboard login token (Dashboard JWT) on the server. The pairing gateway has to be enabled first:

```json
{
  "enable_device_pairing": true,
  "pairing_bind_host": "100.64.0.10",
  "pairing_port": 8766,
  "pairing_public_url": "http://100.64.0.10:8766"
}
```

| Setting | Purpose and default |
| --- | --- |
| `enable_device_pairing` | Enable the one-time QR pairing gateway, default `false` |
| `pairing_bind_host` | Address the gateway listens on, default `127.0.0.1`; the server's Tailscale address is recommended |
| `pairing_port` | Gateway port, default `8766` |
| `pairing_public_url` | Gateway address the phone can reach, empty by default, for example `http://100.x.x.x:8766` |
| `pairing_upstream_url` | Local plugin address the gateway forwards to, default `http://127.0.0.1:6185/api/plug/astrbot_plugin_phone_agent` |

Steps:

1. Confirm that the phone can reach `pairing_public_url`, that the port is free, then save the configuration and reload the plugin.
2. Sign in to the AstrBot dashboard, open the Phone Control dashboard, choose “Scan to connect a phone”, select the device role (`personal` or `bot`) and generate a pairing code.
3. Scan the code with the matching App, or paste the full pairing text shown by the dashboard. Check the server address and the device role before confirming.
4. The pairing code is **valid for 120 seconds and can be used once**. Generate a new one after it expires.

Public addresses must use HTTPS. Pairing over plain HTTP accepts only loopback, LAN or Tailscale addresses. If the gateway is bound to a loopback address, the phone has to reach it through a proxy and cannot connect to `127.0.0.1` directly.

After pairing you can revoke a device individually from the dashboard. A revoked device has its later requests and task steps rejected and must be paired again. If a pairing code was redeemed but the device never finished registering (for example because the response was lost), generate a new code for the same device ID in the dashboard to recover.

After replacing or factory-resetting a phone, the App comes back under a new device ID. Use **Remove** on the old entry first: revoking only invalidates the credential and leaves the row holding the personal or Bot role. Then generate a new code for the same role.

### 6.3 Manual entry (fallback)

The traditional method still works. In the App, open “我的 → 服务器连接” (Server connection) and enter three values:

| Field | What to enter |
| --- | --- |
| Plugin address | `http://<your server>:6185/api/plug/astrbot_plugin_phone_agent` |
| Plugin token | The Dashboard JWT obtained after signing in to the AstrBot dashboard |
| Phone shared token | `app_shared_token` from the plugin configuration |

Enter the plugin address up to `astrbot_plugin_phone_agent`; do not add a specific path such as `/app/state`. If you use a reverse proxy, include its path prefix.

Since App 0.6.0, every token records the server origin it belongs to (scheme, host and port). If the server address changes and no new token is entered, the App clears the old credentials instead of sending them to the new address. This is deliberate, to prevent token leaks. Pair again or re-enter the token after changing the address.

### 6.4 Grant permissions per build

The two builds have different features and need different permissions.

| Permission | Personal (main phone) | Bot (Bot phone) |
| --- | --- | --- |
| Shizuku | Needed for night-guard suspend/restore | Needed for UI tasks |
| Notification access | Needed to query notifications (`phone_notifications`) | Not needed |
| Location | Needed to read the location (`phone_location`) | Not needed |
| Usage access | Needed to read usage time (`phone_usage`) | Optional |
| Health Connect | Needed for health sync | Not applicable |
| Background operation | Recommended | Recommended |
| Notification permission | Needed for local reminders | Optional |

The App's status page shows which capabilities are unavailable; grant the matching permissions as prompted. Shizuku being available does not mean the system has granted location or notification permission.

### 6.5 Test the connection

In the App, tap the button that tests the saved connection. A connected device means it works. Then send this in an authorized private chat:

```text
看看手机电量
```

If it fails, start with “11. Troubleshooting”. The three most common causes are a LAN-only server address, an expired Dashboard JWT, and Shizuku not running.

## 7. Open the WebUI

1. Sign in to the AstrBot Dashboard.
2. Open the Plugins page.
3. Find `astrbot_plugin_phone_agent`.
4. Open “Phone Control” in the plugin's Pages.

The dashboard provides:

- Backend connection status and a connection test. In App mode it probes the phone's command service.
- `control_backend`, `allowed_user_ids`, the App shared token, App direct addresses and the Relay settings.
- “Scan to connect a phone”: generate a pairing code per device role, and view or revoke paired devices.
- Phone overview, health summary, phone reminders (create and cancel), recent tasks and the action log.
- On-demand app policies: restrict and restore individual apps, the temporary focus mode and its default app list.
- Night guard switch and status, one-shot location, and the Baidu Map MCP check.
- Proactive care status.

The dashboard uses AstrBot Dashboard authentication. Token fields only show whether they are configured and are never echoed; saving with the field empty keeps the stored value.

If the page reports that the plugin page bridge is unavailable, confirm that `pages/phone-control/index.html` exists in the plugin directory, then hard-refresh the browser (`Ctrl+F5`). If it still fails, restart AstrBot and confirm that the page source loads `/api/plugin/page/bridge-sdk.js`.

## 8. Authorization

`allowed_user_ids` is the chat user allowlist. When it is empty and `use_private_companion_auth` is off, every phone tool refuses to run. It does not allow everyone.

If Private Companion is installed, you can reuse its authorization instead:

```json
{
  "allowed_user_ids": "",
  "use_private_companion_auth": true
}
```

This is an optional extension and is treated as denied when the extension is unavailable. The plugin does not change Private Companion's personality, memory or proactive messages. See the [Private Companion authorization extension](extensions/private_companion_auth.md).

The dashboard is protected by administrator login. The chat allowlist is not dashboard access control.

By default only `phone_action`, `phone_task_propose`, `phone_app_policy` and `phone_reminder` can run in group chats; use `group_allowed_tools` to change that. Health, location, notification, screenshot, audit and observation tools are private-chat only, so group members never see that data.

## 9. Control and approval

Any action that changes the phone requires a person's approval by default.

1. **Server-side proposals** With the App backend, `phone_action` targets the personal phone. Suspending one app or the default list returns `awaiting_approval=true`. Restores can run immediately. Use `phone_ui_task` to propose opening an app, tapping or entering text on the Bot phone. `allow_legacy_direct_phone_action` applies only to the ADB diagnostics backend.
2. **Scope approval**: a UI task is bound to a device, a single app, the exact text it may type, completion conditions and a step limit. Approval happens in the App's pending-decisions screen or the floating card on the phone. The model can only choose nodes that exist on the page; it cannot invent coordinates or widen the scope.
3. **On-device confirmation**: dangerous actions such as screenshots, screen reading, taps, input and location show a confirmation dialog on the phone, and each can be released individually under “Privacy and automation”. By default only screenshots skip confirmation. Continuous UI tasks additionally require the **Read UI nodes** and **Operate UI** no-confirmation switches to be turned on explicitly on the Bot phone.

```text
You: pause Douyin for me
Her: A task awaiting approval has been started on the phone: suspend com.ss.android.ugc.aweme.lite. Reply “批准” (approve) to run it; valid for 180 seconds.
You: 批准
Her: Done (1 step verified).
```

A proposal is valid for `task_approval_ttl_seconds` (default 180 seconds), and nothing changes on the phone before approval. A task stops with a reason when it is halted, times out, its observation expires, or you are using the phone (`user_active`). Cancelling prevents further steps, but an action that was already sent may still complete. If the result is unknown, check the phone first; the plugin does not automatically replay it.

## 10. UI tasks (optional)

A UI task lets the Bot phone perform several steps inside one app: read the screen, choose one action, execute it, then read the screen again to verify. It is off by default and runs only on the Bot phone.

All of the following are required:

- `enable_ui_tasks`, `enable_task_execute` and `enable_observe_tool` are on.
- The apps the task may operate are listed in `ui_task_allowed_packages`. The default is `tv.danmaku.bili,com.android.chrome,com.android.settings,com.tencent.mobileqq`.
- Shizuku is running on the Bot phone and authorized. To type text, manually enable **Phone Control input** in the system input-method settings (it does not have to become the default keyboard).
- The phone is unlocked with the screen on, and the target app is installed. Handle first-time logins, verification codes and permission dialogs by hand first.

| Setting | Purpose and default |
| --- | --- |
| `enable_ui_tasks` | Master switch for UI tasks, default `false` |
| `enable_task_execute` | Execute approved tasks, default `false` |
| `enable_observe_tool` | `phone_observe` and screen reading, default `false` |
| `ui_task_allowed_packages` | Apps a UI task may operate; default listed above |
| `ui_task_max_steps` | Maximum actions per task, including opening the app; default 8, range 1–12 |
| `ui_task_provider_id` | Model provider used for UI decisions, empty by default (uses the task planning model or the current session model) |
| `task_execute_allowed_actions` | Write actions the fixed-step executor may run, default `suspend_app,unsuspend_app`; fixed tasks started from chat run on the main phone, so the actions actually available there are the suspend/restore actions the main phone allows. To open apps, tap or type on the Bot phone, start a UI task |
| `task_step_timeout_seconds` | Per-step timeout, default 20 seconds; a timed-out step is marked unknown and is not re-sent |
| `task_run_timeout_seconds` | Total budget for one task run, default 90 seconds |
| `task_require_user_idle` | Refuse to run while the phone is in use, default `true` |
| `task_approval_ttl_seconds` | How long a proposal waits for approval, default 180 seconds |
| `enable_ui_vision` | Allow a task to request screenshot and on-device OCR assistance, default `false` |

To start one, describe the goal in chat. The model calls `phone_ui_task` to create a proposal:

```text
在 Bot 手机的 B 站搜索 Kotlin 入门，把前三个标题发给我
```

(Search Bilibili on the Bot phone for Kotlin tutorials and send me the first three titles.)

Check the device, app, allowed text, completion conditions and step limit, then approve in the requester's private chat or on the Bot phone. A QR-paired personal phone can approve only its own tasks. Results include 1–10 verified items with the selected fields. The title is required. Author, duration and URL may be empty.

Limits:

- UI tasks are not guaranteed to work in every app. Games, custom-drawn controls and changing page layouts can stop a task.
- Sensitive steps such as sending, publishing, commenting, logging in, paying, deleting and granting permissions are handed back to you.
- The model receives the visible node text of the current page. Screenshot and OCR assistance requires `enable_ui_vision` and explicit consent within the task.
- Saved tasks, resumed runs and Bot schedules are optional. Saved tasks and resumed runs need fresh approval each time, and Bot schedules require `enable_task_routines`.

See [UI tasks and two devices](docs/UI_TASKS.md) for configuration, completion rules and troubleshooting.

## 11. Troubleshooting

### 401 or 403

First tell apart the four credentials; they are not interchangeable: the phone shared token (`app_shared_token`), the Relay token (`relay_token`), the Dashboard token (the JWT from signing in to the dashboard) and the OpenAPI key used by the chat platform. Then confirm that `allowed_user_ids` contains your user.

### Cannot connect after changing the server address

App 0.6.0 binds credentials to the server origin. When the address changes and the token field is left empty, the App clears the old credentials. Pair again or re-enter the token. This is deliberate, to prevent token leaks.

### The main phone cannot take screenshots, tap or read the screen

This is expected. The main phone only does sensing, reminders and the night guard; send control requests to the Bot phone. The plugin returns `personal_action_not_allowed` in this case.

### Phone is offline

A successful App status sync does not mean the server can reach the phone in the other direction. Check that the App's command service is running, the LAN or Tailscale route, and the phone's background policy, then use the connection test in the dashboard. The status shown there is a snapshot stored by the plugin; it does not probe the phone.

### Shizuku is unavailable after a reboot

Start Shizuku again following the instructions in its app, and confirm that the matching App is still authorized.

### QR pairing fails

Confirm that the pairing code is still within its 120 seconds and unused, that the phone can reach `pairing_public_url`, and that the port is free. Public addresses must use HTTPS.

### A task waits for approval, or reports `user_active`

Approve it in the App's pending-decisions screen or the floating card. If you see `user_active`, unlock the phone and stop using it, then start the task again.

### A UI task fails or asks for help

Check Shizuku, the input method and the **Read UI nodes** and **Operate UI** no-confirmation switches on the Bot phone, and confirm that the target app is in `ui_task_allowed_packages`. Look at the actual state of the phone before starting the task again; the plugin does not automatically replay an action whose result is unknown.

### A reminder did not arrive on time

Reminders are timed and delivered by the server. They are not a system alarm, and an offline phone, background restrictions or missing notification permission can delay them. Check the phone's notification permission, whether the App is syncing, and whether the chat platform is working normally. A reminder that falls due while the phone is offline may be shown later.

### Health data is stale, unconfigured or has no sync records

Check `health_data_source` and the returned `source` first. For Health Connect, check the App's health permission, the sync switch and the last upload. For SQLite, check that `health_db_path` is readable and that the sync job is running. Data older than 180 minutes is marked stale.

### Logs mention an old ADB port

Confirm that `control_backend` is `app`, clear `adb_serial`, then start a new conversation. The old conversation's context may still remember the previous ADB address.

## 12. Reminders, notifications and location

### Reminders

With `enable_reminder_tools` on, `phone_reminder` adds, lists and cancels reminders:

```text
30 分钟后提醒我喝水
看看还没到期的提醒
取消刚才那条提醒
```

(Remind me to drink water in 30 minutes / Show reminders that are not due yet / Cancel the reminder I just created.)

Reminders are timed by the server and delivered back to the conversation that created them. The delay is 1–10080 minutes. Reminders and receipts are stored in `reminders_path`. After a server restart, reminders that fell due within the previous 24 hours are delivered; older ones are only recorded as expired.

The App can also create local reminders directly, which the App shows as a local notification when they fall due. App-created reminders are not sent to QQ.

A reminder is not an exact alarm. Delivery time depends on the server running and on the chat platform.

### Notifications

On the Personal build, grant notification access and turn on `enable_notification_tool` in the plugin. Then `phone_notifications` can read the notifications the phone received:

```text
有人找我吗
```

(Did anyone message me?)

Notifications are stored in `notification_path` and include their text, so protect that file. The Bot build has no notification access.

### Location

With `enable_location_tool` on, `phone_location` reads one location fix on demand. It does not track in the background and does not store coordinates. High-accuracy fixes and address lookup need extra confirmation, and the phone shows its own confirmation dialog.

The App returns WGS84 coordinates and reports the fix time, accuracy and whether the location is mocked. The plugin does not guess or convert coordinates by geography. Address lookup (`include_address`) returns `not_supported` in the current App location implementation.

The Baidu Map MCP requires BD09LL coordinates, as documented by Baidu Maps. The “Baidu Map MCP” check in the dashboard only inspects registered MCP tools; it never collects or sends phone coordinates. See the [Baidu Map MCP notes](docs/BAIDU_MAP_MCP.md).

## 13. App policies and the night guard

### On-demand app policies

With `enable_policy_tools` on:

- `phone_app_policy` suspends or restores a single app, optionally restoring it after a number of minutes. Suspending creates a proposal that has to be approved; restoring runs directly.
- `phone_sleep_mode` temporarily restricts a set of video apps. It takes `packages` and `exempt`, lasts 5–1440 minutes and defaults to 480 minutes.

```text
别让我刷视频两小时
解除视频限制
禁用抖音极速版 30 分钟
恢复抖音极速版
```

(Do not let me watch videos for two hours / Lift the video restriction / Disable Douyin Lite for 30 minutes / Restore Douyin Lite.)

`sleep_guard_packages` and `sleep_guard_exempt_apps` are the default target and exemption lists for `phone_sleep_mode`; both are empty by default. System Settings, SystemUI and the Phone Control packages are protected and cannot be suspended. Policy state is stored in `policy_state_path`. When a restriction expires the plugin attempts an automatic restore; this can fail while the phone is offline, and the plugin does not keep retrying.

These policies only run when you ask for them. They are not continuous monitoring.

### Night guard (optional)

The night guard watches the foreground app on the main phone during a configured time window. If a target video app is detected late at night, it first sends one warning in a private chat. After a grace period, if the app is still being watched, it suspends the app and restores it after a configured delay.

| Setting | Purpose and default |
| --- | --- |
| `enable_night_guard` | Turn on the night guard, default `false` |
| `night_guard_dry_run` | Dry-run mode: observe, record and warn without suspending, default `true` |
| `night_guard_start` / `night_guard_end` | Time window, default `00:30` to `08:00`; a start later than the end crosses midnight |
| `night_guard_check_interval_seconds` | Check interval, default 300 seconds, range 60–3600 |
| `night_guard_status_max_age_seconds` | Heartbeats older than this are stale, default 90 seconds, range 30–600 |
| `night_guard_grace_minutes` | Minutes between the warning and the re-check that decides suspension, default 10, range 1–120 |
| `night_guard_suspend_minutes` | Automatic restore delay after a suspension, default 30 minutes, range 5–480; 0 restores when the window ends |
| `night_guard_consecutive_hits` | Consecutive detections required before a warning, default 2, range 1–10 |
| `night_guard_max_enforcements_per_night` | Maximum suspensions per user per night, default 2, range 1–10 |
| `night_guard_warning_cooldown_minutes` | Quiet time after you release an app, default 60 minutes, range 5–1440 |
| `night_guard_packages` | Video apps to watch; when empty the built-in list is used |
| `night_guard_exempt_packages` | Apps the night guard never touches, empty by default |
| `night_guard_private_only` | Send reminders to private chats only, default `true` |
| `night_guard_warning_llm` | Let the chat model rewrite the warning wording, default `true` |
| `night_guard_warning_llm_timeout_seconds` | Fall back to the fixed template after this many seconds, default 10, range 3–30 |

The night guard also requires `enable_policy_tools`. Keep `night_guard_dry_run=true` for a night or two and check the log until you are sure the warnings work, then turn dry-run off.

Two protections were added in 0.12: a warning that was not delivered never starts the grace countdown, and a real suspension requires a fresh heartbeat newer than the grace deadline; a cached heartbeat does not count. The night guard depends on Shizuku on the main phone. A Shizuku restart, an offline phone or vendor restrictions can all affect it.

## 14. Health data (optional)

Health queries are separate from phone control. With `enable_health_tools` on, `phone_health` selects one source according to `health_data_source`. A single query never adds two sources together.

Values for `health_data_source`:

- `auto` (default): use the phone's health snapshot when it is fresh, otherwise fall back to SQLite.
- `health_connect`: use the phone snapshot only.
- `health_db`: use SQLite only.

### Health Connect (recommended, Personal build only)

1. In Health Connect, select the health app that actually writes the records and confirm its package name. The mainland China build of Xiaomi Fitness hides the Health Connect entry by default, so you have to solve the write step yourself.
2. In the Personal App, open “我的 → Health Connect”, enter that app's package name, grant read permission and turn on sync.
3. The App uploads daily steps, sleep, heart rate, oxygen saturation and calories about every 15 minutes. Missing data is not filled with zeros.

Only `com.mi.health` has been verified on a real device so far. Summaries may be handed to the model service you configured.

### xiaomi-sync / SQLite (fallback)

When Health Connect is not available, deploy [xiaomi-health-sync](https://github.com/ridd1ot/xiaomi-health-sync) on the server:

1. Install it and complete the Xiaomi account login as described upstream. Run a manual sync once and confirm that `data/health.db` was created.
2. Use the script and timer templates in [`deploy/xiaomi-sync`](deploy/xiaomi-sync) to sync every 30 minutes.
3. Enter the path to `health.db` in `health_db_path` (a directory containing the file also works).

The plugin only reads that database and never uploads Xiaomi tokens to the chat platform. See [`deploy/xiaomi-sync/README.md`](deploy/xiaomi-sync/README.md) for the steps.

### Checking whether data is fresh

- A snapshot older than 180 minutes, or a SQLite source whose last sync failed or that has no sync record, is marked stale.
- `available=true` only means there is data to query. It does not mean the data is fresh.
- When a day has no data, the most recent available day may be returned instead. Check the returned date when asking about “today”.

```text
今天走了多少步
昨晚睡了多久
最近心率和血氧怎么样
```

(How many steps did I walk today / How long did I sleep last night / How are my recent heart rate and oxygen saturation?)

See [Health Connect setup and data use](docs/HEALTH_CONNECT.md).

## 15. Private Companion extension

`companion-context` is a separate optional plugin and is off by default. Install it separately:

```bash
cd "$HOME/data/plugins"
cp -R astrbot_plugin_phone_agent/companion-context astrbot_plugin_phone_companion_context
```

Replace the path if your data directory is not `$HOME/data`. After installing, turn on `relationship_mode_enabled` in its own configuration, fill in its own `allowed_user_ids`, and satisfy its private-chat check. On the main plugin side, `enable_autonomy_scheduler` (default `true`) lets it evaluate periodically whether to send proactive care, and `autonomy_check_interval_seconds` (default 300 seconds) sets the interval. Evaluation only happens when a fresh phone heartbeat and a recorded private session exist.

The phone status summary comes from fresh heartbeats of the main phone. It contains only the foreground package name, a coarse activity category and battery level, with no screen text, contacts or message content. The health summary follows the main plugin's `health_data_source`. Since 0.12, the main plugin's switches and current allowlist are re-checked before every evaluation, and the bridge is no longer called once the main plugin is turned off.

Proactive care itself is off by default and is controlled by the bridge plugin's own configuration. The bridge does not execute phone actions and does not grant phone permissions. See the [7.x adaptation and autonomous decisions](docs/PRIVATE_COMPANION_719_ADAPTATION.md).

## 16. ADB diagnostics backend

`control_backend=adb` is for diagnostics only and is not the normal way to use the plugin. It requires a working `adb` on the server and the settings `adb_path` (default `adb`), `adb_serial` (empty by default) and `command_timeout_seconds` (default 20 seconds). `adb_full_port_scan` (default `true`) controls whether all TCP ports are scanned when optional ADB diagnostics are recovered.

UI tasks, `phone_observe`, `phone_usage`, `phone_location` and `phone_screenshot` all require `control_backend=app` and are unavailable on the ADB backend. Keep `app` for daily use.

## 17. Relay fallback deployment

The Relay is a task queue that you host yourself. Its source is [`deploy/relay/relay_server.py`](deploy/relay/relay_server.py) and it depends only on the Python standard library. When the server cannot reach a phone directly, the plugin puts commands into the queue and the phone polls, claims them and reports results. The Relay does not execute phone actions.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Health check; returns `service=phone-agent-relay` and related fields |
| `POST /task` | The plugin enqueues a task; `idempotency_key` deduplicates submissions |
| `GET /poll` | A phone claims a task; the Bot build uses `targeted_only=true` to claim only tasks addressed to it |
| `POST /renew` | Extends the lease |
| `POST /result` | The phone reports a result; repeated submissions from the same device succeed idempotently |

### Step 1: create the service directory and environment file

```bash
mkdir -p "$HOME/phone-agent-relay" "$HOME/data" "$HOME/.config/phone-agent-relay"
cp deploy/relay/relay_server.py "$HOME/phone-agent-relay/"
chmod 700 "$HOME/.config/phone-agent-relay"
```

Save the settings below as `~/.config/phone-agent-relay/relay.env`, replacing the placeholder token:

```dotenv
RELAY_TOKEN=REPLACE_WITH_A_RANDOM_LONG_TOKEN
RELAY_HOST=127.0.0.1
RELAY_PORT=8791
RELAY_REQUIRE_DEVICE_ID=0
RELAY_RATE_LIMIT=120
RELAY_TASK_RATE_LIMIT=30
```

You can generate the token with `openssl rand -hex 32`. Then run:

```bash
chmod 600 "$HOME/.config/phone-agent-relay/relay.env"
mkdir -p "$HOME/.config/systemd/user"
```

### Step 2: systemd user service

Save this as `~/.config/systemd/user/phone-agent-relay.service`:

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

Start it:

```bash
systemctl --user daemon-reload
systemctl --user enable --now phone-agent-relay.service
systemctl --user --no-pager status phone-agent-relay.service
journalctl --user -u phone-agent-relay.service -n 60 --no-pager
```

For system-wide deployment, use [phone-agent-relay.service](deploy/relay/phone-agent-relay.service). Install the script at `/opt/phone-agent-relay/relay_server.py` and the environment settings above at `/etc/phone-agent-relay.env` (root-owned, mode 0600). systemd runs the service as a dynamic user and manages `/var/lib/phone-agent-relay/`. When migrating, stop the old service, back up its state and transfer the queue into `relay_state.json`. Verify access by the new service before switching traffic.

To keep it running after you disconnect over SSH, an administrator can enable linger for that user. Keep `systemctl --user` and system-level `sudo systemctl` apart.

### Step 3: HTTPS reverse proxy

The Relay listens on `127.0.0.1:8791` by default. Expose it over HTTPS through Nginx or Caddy, and never publish the unencrypted port to the Internet. Caddy example:

```caddy
relay.example {
    reverse_proxy 127.0.0.1:8791
}
```

Replace this with your own domain and configure DNS, the certificate and the firewall. The proxy must pass `Authorization` and `X-Relay-Device-ID` through and must not cache responses. When it is mounted under a subpath such as `/phone-relay`, strip the prefix correctly.

Verify:

```bash
read -rsp "Relay Token: " PHONE_RELAY_TOKEN; echo
curl --max-time 10 -H "Authorization: Bearer $PHONE_RELAY_TOKEN" \
  "https://relay.example/health"
unset PHONE_RELAY_TOKEN
```

Expect `success=true` and `service=phone-agent-relay`. For 401 check the token; for 404 check the proxy path; for TLS failures check the domain and certificate.

### Step 4: the phone side

Enter the same Relay address and token in the App's settings. The App polls the queue, claims the commands addressed to it, runs them through its local command executor and reports the results. Polling is affected by the Android version and battery policy and is not guaranteed to be prompt.

### Step 5: plugin configuration

```json
{
  "relay_base_url": "https://relay.example",
  "relay_token": "the same token used by the Relay and the phone"
}
```

Direct addresses remain the first choice. The plugin tries direct delivery first and only queues a command in the Relay when transport fails; a result the phone explicitly rejected is not enqueued again.

### Leases, isolation, capacity and timing

| Item | Current default or behaviour |
| --- | --- |
| Claim lease | 5 minutes, extended with `POST /renew`; a task that is not finished in time becomes claimable again |
| State storage | The JSON file named by `RELAY_STATE`, holding the queue and reported results |
| Pending capacity | At most 64 tasks |
| Task and result retention | 24 hours |
| HTTP request body | At most 4 MiB; larger bodies get 413 |
| Normal request rate limit | `RELAY_RATE_LIMIT=120` per 60 seconds |
| Task creation rate limit | `RELAY_TASK_RATE_LIMIT=30` per 60 seconds |
| Stale commands | A pending command older than 1800 seconds (`RELAY_STALE_SECONDS`) is no longer delivered |
| Persistence | Enqueue, claim and completion are written to disk before memory is updated; a write failure returns 503 and leaves no phantom task |

With `RELAY_REQUIRE_DEVICE_ID=1`, the phone must send the same `X-Relay-Device-ID` on `/poll`, `/renew` and `/result`. This checks **ownership after a task is claimed**, so another device cannot renew or report it.

App commands carry `created_at` and `deadline`, and the phone refuses a command after its deadline. If the phone polls a long time later, the command may already have expired. A wait timing out does not mean the phone did not run it. Check the actual result before retrying.

## 18. Available tools

| Tool | Purpose | Switch |
| --- | --- | --- |
| `phone_action` | Read personal phone status, propose app suspension or release a hold | None (always on) |
| `phone_task_propose` | Plan a multi-step fixed task and create a proposal awaiting approval | `enable_task_execute` |
| `phone_ui_task` | Create a UI task proposal for the Bot phone | `enable_ui_tasks`, `enable_task_execute`, `enable_observe_tool` |
| `phone_task_status` | Read a task's progress and verified results | None (always on) |
| `phone_saved_task` | List saved tasks, or propose one with parameters | None (always on) |
| `phone_observe` | Read foreground app, battery and other status | `enable_observe_tool` |
| `phone_usage` | Read app usage time | `enable_usage_tool` |
| `phone_reminder` | Add, list and cancel reminders | `enable_reminder_tools` |
| `phone_notifications` | Read notifications forwarded by the phone | `enable_notification_tool` |
| `phone_screenshot` | Capture the screen and send it to the conversation (Bot phone) | `enable_screenshot_tool` |
| `phone_location` | Read one location fix on demand | `enable_location_tool` |
| `phone_app_policy` | Suspend or restore a single app | `enable_policy_tools` |
| `phone_sleep_mode` | Temporarily restrict video apps | `enable_policy_tools` |
| `phone_health` | Query health data | `enable_health_tools` |
| `phone_audit` | Read action metadata without tokens or message bodies | `enable_audit_tool` |

Fixed tasks started from chat through `phone_task_propose` and `phone_saved_task` target the main phone, and every step is checked at approval time: only actions the main phone allows can run, and the available write actions are also limited by `task_execute_allowed_actions`. To have the Bot phone open an app or operate the screen, use `phone_ui_task`.

## 19. Security notes

- Expose the phone App's command service only through Tailscale or a trusted private network. A Relay on the public Internet must use HTTPS.
- Never commit the phone shared token, the Relay token, Xiaomi tokens, SSH passwords or server configuration.
- Use `allowed_user_ids` to restrict who can control the phone.
- This plugin does not accept arbitrary shell commands, and the App only executes a fixed command set.
- The main phone does not perform remote control. Control actions run only on the Bot phone.
- Location is not a background feature. It is read only for an explicit request or when a task needs it.
- Android may show “Managed by Shell” for `pm suspend`. This is an OS label for the source of the suspension and cannot be changed by the plugin.

## Used projects

- [AstrBot](https://github.com/AstrBotDevs/AstrBot)
- [Shizuku](https://github.com/RikkaApps/Shizuku)
- [Tailscale](https://github.com/tailscale/tailscale)
- [xiaomi-health-sync](https://github.com/ridd1ot/xiaomi-health-sync)
- [mi_fitness_data_bridge](https://github.com/shkyyy18/mi_fitness_data_bridge)
- [mi_fitness](https://pypi.org/project/mi-fitness/)

More documentation in this repository:

- [Private Companion authorization extension](extensions/private_companion_auth.md)
- [Proactive context plugin source and configuration](companion-context)
- [xiaomi-sync wrapper script and service templates](deploy/xiaomi-sync)
- [Relay service and templates](deploy/relay)
- [App API v3](docs/APP_API_V2.md)
- [UI tasks and two devices](docs/UI_TASKS.md)
- [Changelog](CHANGELOG.md)

## License

Original code in this repository is licensed under the [MIT License](LICENSE). Third-party dependencies and optional integrations keep their own licenses; this grant does not relicense upstream Private Companion code or server-local modifications.
