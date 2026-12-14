# Phone Control App API v3

This document describes the app-facing dashboard routes. The command envelope
sent to Android remains schema version 1 and is unchanged.

The routes are registered below the plugin prefix
`/astrbot_plugin_phone_agent`. AstrBot's dashboard authentication protects the
routes; write routes additionally reject a different `Origin`. They do not
perform an Android health probe unless explicitly requested by a device route.

## Device connection check

`GET /app/diagnostics?device_id=<id>` returns registration and heartbeat
information with `direct_verified` set to `null`. Add `&probe_direct=true`
to request a read-only `/health` check from the plugin to that phone.
`direct_verified` is true only when the phone reports the requested ID and
the device binding is still current. Older phones may omit the ID, in which
case the plugin returns false. This check covers the direct route only.
The personal app listens on port 8260 and the Bot app on port 8261 when
configured for direct commands. Relay polling has its own status.

## Runtime safety checks

Optional routes recheck their feature switch for each request, including after
runtime configuration changes. Most optional routes disabled at startup are
omitted until plugin reload; the Health Connect upload and clear routes remain
registered and enforce their checks on each request. `POST /device/command` requires `enabled=true` and the App
backend, and rejects disabled screenshot, observation, location, usage and policy
actions. `args` must be a JSON object containing finite numbers. Policy commands
cannot target protected system/control packages. These checks complement the
host's Dashboard authentication and Android's local approval controls.

Notification ingestion returns `503 storage_unavailable` on persistence failure
and restores its previous in-memory state, so the same batch can be retried.
Private chat task approvals do not require the night guard to be enabled.

## Care preview

POST /app/care/preview uses the observation feature gate and write-origin checks.
It requires a fresh heartbeat and an allowlisted, recorded private target.
The bridge always receives preview=true; the request body cannot enable sending.
The result reports evaluated, preview, sent, outcome and reason. A successful
HTTP response means the diagnostic completed, not that a model ran or sent a message.
Quiet hours, cooldown and model budgets continue to apply. Preview consumes one
model evaluation when it runs, but does not consume a send slot or update the
automatic care deduplication cache.

## Health Connect summaries

Added in plugin 0.9.2 with App 0.3.27. Plugin 0.9.3 accepts one validated
origin package, and App 0.3.28 lets the user select it. Both endpoints use the configured
Dashboard JWT at `/api/plug/astrbot_plugin_phone_agent`; the phone shared Token
does not authenticate these routes. Browser cross-origin writes are rejected.

`POST /app/health/snapshot` requires the plugin and `enable_health_tools` to be
enabled, and `device_id` must match the currently registered phone. The App
uploads only after the user grants Health Connect reads and enables the separate
server-sync switch. Example (generate the capture time, dates and ID for each read):

```json
{
  "schema_version": 1,
  "source": "health_connect",
  "device_id": "registered-device-id",
  "snapshot_id": "unique-snapshot-id",
  "captured_at": 1794312000.0,
  "zone_id": "Asia/Shanghai",
  "origin_packages": ["com.mi.health"],
  "status": "ok",
  "granted_types": ["steps"],
  "days": [{"date": "2026-11-10", "metrics": {"steps": 120}}]
}
```

The upload limit is 64 KiB, with at most seven unique daily rows. `captured_at`
is Unix seconds, no more than 24 hours old or 300 seconds in the future.
Allowed types are `steps`, `sleep`, `heart_rate`, `oxygen_saturation`, and
`calories`. The corresponding numeric metrics are `steps`, `sleep_minutes`,
`heart_rate_avg/min/max`, `spo2_avg/min`, and `active_calories_kcal`. Unknown,
non-finite, out-of-range or ungranted metrics are rejected. Missing metrics are
omitted, never filled with zero. `origin_packages` contains exactly one valid
Android application package identifier; the payload cannot combine sources.
`com.mi.health` remains the default and is the only source verified on a real device.

## Location and map diagnostics

`GET /location?high_accuracy=false&include_address=false&timeout=10` requests one
on-demand location fix through the configured App or Operit backend. The App
reports `coord_type=wgs84`, capture time, monotonic age, mock status, provider,
and accuracy when the Android provider supplies it. Address status is
`not_supported` when requested through the current App provider; a successful
GPS fix does not mean an address was resolved.

The response may contain `map_handoff`, built from already registered MCP tool
metadata. `GET /map/status` checks tools without requesting phone location or
calling a map service. Its `sent_to_map` field is false. A compatible registered
BD09LL reverse-geocoding tool can produce a schema-based next step; WGS84 and
GCJ02 fixes remain blocked unless an actual coordinate converter is registered.
Never relabel coordinates as a conversion.

`status` is `ok`, `permission_denied`, `unavailable`, `read_failed`, or `disabled`.
Non-`ok` snapshots must have empty `days` and invalidate the previous values;
an accepted status report does not mean health data was read successfully.
A successful response has `success=true`, `accepted=true`, `duplicate`,
`received_at` and `source_mode`. Repeating an identical `snapshot_id` is
idempotent and does not refresh the stored timestamp. Reusing its ID for
different content or replacing a newer snapshot is rejected.

`POST /app/health/clear` accepts `{"device_id":"registered-device-id"}` and
returns `{"success":true,"cleared":true}`. It permits deletion after the health
feature or plugin switch is disabled, but still requires authentication, the
current device and allowed origin. Deletion is idempotent for the same device.
The App stops local reads when synchronization is disabled and persists a
pending clear for retries while offline. Permission changes are reported on
the next read; offline revocation cannot immediately remove a server copy.

| HTTP | `error_code` / meaning |
| --- | --- |
| 400 | `invalid_json`, `invalid_schema`, `invalid_source`, `invalid_device`, `invalid_snapshot_id`, `invalid_capture_time`, `invalid_zone`, `invalid_permissions`, `invalid_days`, `invalid_day`, `invalid_date`, `invalid_metrics`, `invalid_metric_value` |
| 401 | Dashboard authentication rejected or expired; response format is owned by AstrBot |
| 403 | `forbidden`: plugin/health feature disabled or write-origin check failed; the host may also reject authentication |
| 404 | Wrong plugin URL or server version without this endpoint |
| 408 | `body_timeout`: health upload body was not received within the allowed time |
| 409 | `device_changed`, `snapshot_conflict`, `snapshot_older_than_current`, `snapshot_invalidated` (an earlier in-flight upload lost a race with explicit clear) |
| 413 | `payload_too_large` |
| 503 | `storage_unavailable` |

The server stores only the latest snapshot under plugin data, separately from
the xiaomi-sync database. Health queries and the care bridge use the same
`health_data_source`: `auto` chooses a fresh snapshot from the current phone,
otherwise SQLite; `health_connect` chooses only the snapshot; `health_db` chooses
only SQLite. Values from different sources are never added. A snapshot is fresh
for at most three hours after capture, which does not establish the recency of
every measurement. Consumers must inspect both `source` and the daily dates.

## State

`GET /app/state` returns immediately from plugin memory and disk:

```json
{
  "success": true,
  "api_version": 3,
  "server_time": 1760000000.123,
  "backend": "app",
  "features": {"reminders": true, "audit": true},
  "reminders": [{"id":"app-...","text":"喝水","due":1760000060,"source":"app","status":"pending"}],
  "recent_commands": [],
  "timeline": [{"id":"tl-...","type":"reminder","title":"提醒","body":"喝水","related_task_id":null,"timestamp":1760000000.123,"event":"reminder_due","notify":true,"notification_id":"reminder-app-...","reminder_id":"app-..."}]
}
```

`timeline` contains the latest 100 events. `notify` is true only for a
reminder due event. The app polls this list and deduplicates by
`notification_id`; the plugin does not push an app reminder directly.

## State additions in `api_version: 3`

`GET /app/state` reports `api_version: 3` and carries these extra blocks:

| Field | Meaning |
| --- | --- |
| `night_guard` | `enabled`, `window` (`HH:MM-HH:MM`), `in_window`, `dry_run`, `packages` (resolved watch list) and `states` keyed by user (`phase`, `foreground_package`, `owned_suspended`, `enforcement_count`, `last_error`). |
| `sleep_mode` | `manual_active`, `until`, `suspended` — the on-demand "守夜" restriction, separate from the night guard. |
| `device_last_status` | Last accepted heartbeat: `battery_percent`, `charging`, `foreground_package`, `screen_interactive`, `shizuku_ready`, `app_version`, `foreground_debug`, `reported_at`, `received_at`. `reported_at` is the phone's own sampling time; a sample older than `night_guard_status_max_age_seconds` must be treated as stale. |
| `care` | Read-only snapshot written by the optional companion bridge: `mode`, `quiet_hours`, `in_quiet_hours`, `daily_limit`, `eval_daily_limit`, and `users[uid]` = `sent_today`, `remaining`, `eval_today`, `last_sent_at`, `recent[]` (`outcome`, `reason`, `detail`, `at`). `null` until that bridge installs. |
| `task_runs` | Latest five dry-run task records (see below). |
| `task_grants` | Active scoped grants. |

`care` is written by the companion plugin, not by the phone plugin; a missing
block means "unknown", never "disabled".

## Task dry-run

`POST /app/task/plan` accepts:

```json
{"goal":"帮我把B站暂停一会儿","subject":"1000000001","grant_id":"optional-hex"}
```

- Requires a registered device (`409 no_device` when there is none) and the
  `observe_tool` feature.
- Plans the goal with a deterministic rule set, **observes for real** from the
  heartbeat cache, and **simulates** every write step. No command reaches the
  phone.
- Each simulated step carries
  `verify = {would_execute, grant_ok, reason, dry_run}`, where `reason` is one
  of `grant_missing`, `grant_expired`, `grant_subject_mismatch`,
  `grant_device_mismatch`, `grant_action_not_allowed`, `grant_package_required`
  or `grant_package_not_allowed`.
- `run.status` is `done` or `failed` (`observation_stale` when the cached
  observation is too old); `run.summary` is
  `{dry_run, planned, observed, simulated, blocked, failed}`.

The response is `{ "success": true, "run": { ... } }`. Runs are persisted under
`task_runs_path` with a capped history and also appear in `/app/state`.

## Task execution (stage 3)

`POST /app/task/run` accepts:

```json
{"goal":"回到桌面","grant_id":"...","allow_while_active":false}
```

- Requires `enable_task_execute` (default **false**), a registered device and a
  valid, unexpired grant; otherwise `403 disabled`, `409 no_device` or
  `409 grant_required`.
- The run is synchronous and bounded by `task_run_timeout_seconds` (default 90).
- Every write step is verified with a **live** observation taken after the
  command. The periodic heartbeat is far too slow to prove a step worked, so
  `_task_observe_live` asks the phone for its state directly.
- Postconditions: `open_app` → foreground equals the package; `close_app` and
  `suspend_app` → foreground differs (suspend also needs `device_verified`);
  `unsuspend_app` → device verified; `lock_screen` → `screen_interactive: false`;
  `home`/`back` → the foreground changed.
- Step failures never retry: `grant_missing`, `grant_expired`,
  `grant_step_limit`, `action_not_enabled`, `protected_package`, `command_error`,
  `timeout`, `foreground_mismatch`, `still_foreground`, `not_verified`,
  `no_change`, `screen_still_on`, `stale_observation`.
- `step.verify` is `{reason, detail, command_success, verified, observed_at}`.
  `command_success` is only the command's own acknowledgement and `verified` is
  the device's own post-check; **success is `reason == "ok"`**, nothing else.
- A `suspend_app` that fails rolls back only when the same grant covers
  `unsuspend_app`; otherwise the summary carries `restore_pending`.

### Idle guard

Unless the caller passes `allow_while_active: true`, a run is refused with
`refused: "user_active"` when the screen is interactive and the foreground app
is neither a launcher nor one of the task's own target packages. Nothing is sent
to the phone in that case. The override is recorded in `run.summary` and the
audit log so an execution during someone's active session stays traceable.

`POST /app/grant` accepts `{actions, packages, ttl_seconds, max_steps}` and
returns `{grant_id, expires_at}`. `actions` must name write actions; the
package-bound ones (`open_app`, `close_app`, `suspend_app`, `unsuspend_app`)
require `packages`. `ttl_seconds` is clamped to 30–600 and `max_steps` to 1–3.

Since 0.9.1, `max_steps` is a durable cumulative write budget for that grant,
including across runs. Package actions require a nonempty explicit package
allowlist; an empty list does not authorize arbitrary apps. Approval grants are
bound to the approved run. Previewing does not spend budget. Legacy grants that
lack a usage ledger must be reissued after upgrading. Device identity or endpoint
changes stop the run; already dispatched operations may still complete.

Device-bound Relay submissions require relay 0.9.1 (`targeted_tasks=true` in
authenticated `/health`). The queue's optional `target_device_id` pins the task
to the matching `X-Relay-Device-ID` claimant; App 0.3.26 already sends this header.
`POST /app/task/cancel` accepts `{run_id}` and only flags the run.

## App reminders

`POST /app/reminders` accepts exactly the following useful fields:

```json
{"text":"喝水","minutes":15,"request_id":"550e8400-e29b-41d4-a716-446655440000"}
```

`minutes` is an integer from 1 through 10080. `request_id` is a UUID and is
idempotent. Repeating it with the same text and duration returns the original
reminder; changing either field returns HTTP 409. NaN, Infinity, invalid JSON,
booleans, fractional numbers and invalid parameter values are rejected. Unknown fields are ignored.

The response is `{ "success": true, "reminder": { ... } }`, where the reminder
has `id`, `text`, `due`, `source: "app"`, and `status: "pending"`.

`POST /app/reminders/cancel` accepts `{"reminder_id":"app-..."}` and returns
`status: "cancelled"`. A reminder already fired, expired, or cancelled returns
`status: "already_finished"` so cancellation is safe to retry.

App reminders are stored with an empty chat session. On due, the plugin first
atomically persists a timeline event, then removes the pending reminder. Recent
overdue reminders are recovered after a restart; reminders older than 24 hours
produce a non-notifying `reminder_expired` event. Chat-created reminders keep
their old QQ delivery and also write the timeline event.

## Command set

The envelope is schema version 1. `device_app.py` `COMMAND_ACTIONS` and the
app's `COMMAND_ACTIONS` in `Protocol.kt` are the same closed set; a command
outside it is refused on both sides.

| Group | Actions |
| --- | --- |
| Device | `status`, `quick_status`, `ping`, `foreground_app` |
| Apps | `open_app`, `close_app`, `suspend_app`, `unsuspend_app`, `suspend_video_apps`, `unsuspend_video_apps` |
| Keys | `back`, `home`, `lock_screen`, `wake_screen`, `key_event` |
| Screen read | `screen_text`, `screenshot`, `usage_stats` |
| UI automation | `tap`, `long_press`, `swipe`, `scroll`, `input_text` |
| Bound UI tasks | `ui_snapshot`, `ui_action`, `ui_visual_snapshot`, `ui_visual_action` |
| Other | `location`, `send_notification` |

The full set applies to the Bot build. The personal build accepts `ping`,
`status`, `quick_status`, `foreground_app`, `location`, `usage_stats`,
`send_notification` and the four suspend/unsuspend commands. The chat tool
`phone_ui_task` proposes a scoped Bot task. Low-level input arguments follow.

- `tap`: `x`, `y` (0..10000)
- `long_press`: `x`, `y`, optional `duration_ms` (100..10000, default 500)
- `swipe`: `x1`, `y1`, `x2`, `y2`, optional `duration_ms` (50..10000, default 300)
- `scroll`: `direction` = `up` | `down` | `left` | `right`, optional `duration_ms`
- `input_text`: `text`, 1..500 characters, no control characters
- `key_event`: `key_code` from a fixed allowlist

Out-of-range or malformed arguments fail with `error_code: bad_args` and are
never interpolated into the shell. Text is single-quote escaped before it
reaches `sh -c`.

### Confirmation

The app checks `DANGEROUS_ACTIONS` locally, including `screen_text`,
`screenshot` and UI automation. The user can opt specific actions out in
隐私与自动化. The Bot build defaults to allowing `screenshot` without a
second prompt. The personal build starts with an empty opt-out list.
The server approval flag applies only to `suspend_app` and `unsuspend_app`.

## Screenshots

`screenshot` returns a downscaled JPEG inside the result envelope rather than
writing to the gallery:

```json
{"format":"jpeg","width":1080,"height":1920,"bytes":184320,"data_base64":"..."}
```

The app scales the longest edge to 1600 px and encodes JPEG at quality 75, and
refuses anything above 2.2 MB. The plugin decodes the image into its screenshot
directory and sends it to the requesting conversation. The plugin keeps the
latest 20 files by default. The `phone_screenshot` tool is the
LLM entry point and requires `enable_screenshot_tool`.

## Forwarded notifications

`POST /app/notifications` accepts a batch from the app's notification listener:

```json
{"notifications":[{"key":"0|com.example|1|null|10001","package":"com.example",
  "title":"标题","text":"正文","posted_at":1760000000.0}]}
```

`key` is idempotent; a repeated key is ignored. The store keeps the latest 200
entries and requires `enable_notification_tool`. `GET /app/notifications`
returns them, and the `phone_notifications` tool exposes them to the LLM.
Notification text is personal data: exclude `phone_agent_notifications.json`
from backups you publish.

## Direct transport

`app_direct_urls` lists alternate addresses for the same personal phone.
The plugin considers these addresses before the registration list and may
reuse the last reachable URL first. Secondary phones use their own registered
addresses. A health probe gets up to 1.5 seconds per candidate. Direct and
Relay attempts share a single command timeout budget.

A result must match `type=result`, schema version, command ID and action.
An `output` string containing a JSON object or array is decoded for tools.
A matching rejection is final. After a UI command is posted, a lost response
leaves its outcome unknown. Other transport failures may try a different
route with the same command ID.

The phone stores a command identity digest and a recovery marker before
execution. The local receipt journal retains up to 4,096 entries and 2 MiB.
Under pressure it protects the last 600 seconds of receipts and refuses new
work if those entries alone fill the journal. A replay of a successful
screenshot, screen text or location read returns `result_not_cached`.
Replaying a successful UI snapshot returns `ui_snapshot_expired`.

### Attempt windows and transport error codes

The per-URL command attempt is capped at 8 seconds for actions that answer in
milliseconds. Inherently slow reads — `screen_text`, `screenshot`,
`usage_stats`, `status`, `quick_status`, `location` — get a 35-second window so
a healthy-but-slow device still answers (issue #1: a uiautomator dump can take
longer than the old flat cap). The window never exceeds the caller's remaining
budget.

Transport failures carry an `error_code`: `timeout` when the phone accepted
the connection but did not answer inside the attempt window,
`connection_failed` when the connect or socket broke. A busy phone and a wrong
address are therefore distinguishable in tool results.

On the app side `screen_text` is bounded too: the uiautomator dump runs under
`timeout 8` with its own shell leash, the temp file is removed before each
dump so a stale one is never read, and the top activity's `dumpsys` view
hierarchy is the fallback. If both sources produce nothing the command fails
with `error_code: ui_dump_unavailable` instead of holding the connection open.

## Device status heartbeat

`POST /device/status` accepts a periodic status heartbeat from the app:

```json
{
  "device_id": "phone-abcd1234",
  "app_version": "0.3.0",
  "battery_percent": 42,
  "charging": false,
  "foreground_package": "tv.danmaku.bilibilihd",
  "screen_on_seconds_today": 12345,
  "screen_interactive": true,
  "shizuku_ready": true,
  "reported_at": 1760000300.0
}
```

The app posts this every 30–60 seconds after the first local status refresh.
Upload failure updates connection state but does not clear the local snapshot
or block the command server. The `device_id` must match the registered device;
otherwise the heartbeat is rejected with HTTP 400.

`screen_interactive` is `true` when the screen is on, `false` when off, and
absent/null when the state cannot be read — the night guard never treats
unknown as on. For heartbeats, the server records missing or invalid
`reported_at` values and clock differences over five minutes as `null`.
`received_at` is the server receipt time and is used for diagnostics only.

## Night guard

The night guard is a deterministic background state machine, not an LLM loop.
When `enable_night_guard` is on and the current local time is inside the
configured `[night_guard_start, night_guard_end)` window (crossing midnight if
start > end), the plugin periodically observes the foreground app from the
heartbeat cache and, if it matches a configured `night_guard_packages` entry
for `night_guard_consecutive_hits` observations in a row, sends one private-chat
warning. After `night_guard_grace_minutes` it re-checks; if the same package is
still foreground, it calls the existing verified `_execute_app_policy(disable)`
path to suspend that single package.

Key safety properties:

- `night_guard_dry_run=true` observes, warns and audits but never suspends.
  The first production deployment should keep this on for at least one night.
- The guard only restores packages in its own `owned_suspended` list. It never
  calls `phone_sleep_mode(stop)` or restores packages suspended by other
  sources (manual policies, other tasks).
- `night_guard_private_only=true` (default) rejects group chat sessions; the
  warning goes to the last recorded private `unified_msg_origin` for the user.
- State is persisted to `night_guard_state_path`; it contains only package
  names, timestamps and phase — never tokens, screen text or notification
  bodies.
- A private chat message containing a release phrase ("解开", "解除限制",
  "恢复视频", "让我继续用") triggers an immediate restore of guard-owned
  packages and enters a cooldown so the guard stays quiet for
  `night_guard_warning_cooldown_minutes`.
- The guard requires `control_backend=app`; in Operit mode it skips cleanly.

The `GET /status` response now includes a `night_guard` section with the
current window, dry-run flag, package list and per-user state summary.

