# Alfred

A voice butler in the Batman mood: Alfred, keeper of the cave. Alfred runs
Claude (through the Claude Agent SDK and the user's Claude Code login) on this
Linux PC, and the user talks to it from an Android phone or a window on the PC.

## Layout

| Path | What |
|---|---|
| `core/alfredo/server.py` | FastAPI on port 47900: static UI, `/ws` WebSocket, pairing API |
| `core/alfredo/brain.py` | `Butler`: one long conversation (Claude, or Codex via `codex.py`, per the active account) shared by every screen; the approval gate |
| `core/alfredo/auth.py` | Device tokens (only SHA-256 digests stored), one-time 6-digit pairing codes, revoke |
| `core/alfredo/guard.py` | Risk of an action (`high` for kubectl/helm/rm -rf/sudo/...) and the current kube context |
| `core/alfredo/brain.py` `send_to_phone` | In-process MCP tool: copies a file to `~/.config/alfredo/outbox/<id>/`, emits a `file` event (card in the chat). `/api/files/<id>` serves it to paired devices; Android saves it to Downloads/Alfred via MediaStore and opens it. Refuses Alfred's own config dir. Tests: `core/tests/test_send_file.py` |
| `core/alfredo/accounts.py` | Claude accounts: `default` (this computer's login), `login` (full `claude auth login` into `~/.config/alfredo/accounts/<id>/` = `CLAUDE_CONFIG_DIR`; its `projects` links to `~/.claude/projects` so switching resumes the same session), legacy `token` (setup-token, can't read usage). `accounts.json` 0600, never sent to screens. CLI: `python -m alfredo.accounts list|use|remove`. Tests: `test_accounts.py`, `test_usage.py` |
| `core/alfredo/codex.py` | Alfred on Codex instead of Claude. `CodexEngine` drives `codex app-server` (JSON-RPC lines): approval policy `untrusted` + `danger-full-access`, so every ask (`item/commandExecution|fileChange/requestApproval`) goes through `Butler._can_use_tool`; Alfred's MCP tools are given as `dynamicTools` (answered on `item/tool/call`). Events map to the same `delta`/`text`/`tool`/`tool_result`/`progress`. Accounts: `codex` = this computer's `~/.codex` login (listed when signed in), kind `codex` = `CODEX_HOME` under `accounts/codex-<id>/`, added by `CodexLogin` (ChatGPT device code: screen shows link + code, nothing pasted). Each Codex account keeps its own thread (`state.json` `codex_threads`); switching engine or Codex account hands the new one the recent conversation (`Butler.handoff`). Usage/limits from `account/rateLimits/read`. Binary: `ALFREDO_CODEX`, PATH, or the VS Code/Cursor extension. Tests: `test_codex.py` with `tests/fake_codex.py` |
| iPhone (web app) | No native iOS app (needs a Mac): the same `ui/` as a Home Screen web app. `core/alfredo/tls.py`: Alfred's own name-constrained CA (private IPs + this host's names only) in `~/.config/alfredo/tls/`, server cert for `_addresses()` (renewed when they change); `__main__.py` serves HTTPS on `ALFREDO_HTTPS_PORT` (47943, needs `ufw allow 47943/tcp`) beside plain 47900. `/alfred.mobileconfig` = the CA as an iOS profile; `ui/iphone.html` = step-by-step setup (Pair a phone shows its address). `core/alfredo/webpush.py`: Web Push (RFC 8291/8292, own code, VAPID key in `push.json`), only to known push services; `server.broadcast` pushes NOTABLE events to subscribed devices whose screen isn't showing Alfred (`{"type":"visible"}` over the socket). `ui/sw.js` shows them; menu "Notifications" (web app only, `body.is-webapp`). Tests: `test_iphone.py` |
| `core/alfredo/login.py` | Add an account from the app: `claude auth login --claudeai` in a pty with a fresh config dir, screens get only the link, Alfred types the pasted code then Enter separately (a long code is a paste; an Enter in the same burst is lost). Success = exit 0; notes the new keychain item (diff of `security dump-keychain` names). Uses the newest `claude` on PATH. Tests: `test_login.py` |
| `core/alfredo/usage.py` | Usage per account from `api.anthropic.com/api/oauth/usage` (same as `/usage`), reading each sign-in from the keychain or `.credentials.json`. Renews only Alfred's own non-active sign-ins (`platform.claude.com/v1/oauth/token`, written back). `/api/usage`, pushed as `usage` events every `ALFREDO_USAGE_SECONDS` (300) with alerts at 75/90/100%. Menu: Accounts and usage |
| `core/alfredo/records.py` | `audit.jsonl`, `usage.json` (daily cap `ALFREDO_DAILY_USD`), `memory.md`, `rituals.json` |
| `core/alfredo/schedule.py` | Daily rules: a quick button with `at` (`HH:MM`, local) and optional `days` (`mon`..`sun`) runs by itself once a day (`schedule.json` remembers runs; a rule saved after its time waits for tomorrow; up to `ALFREDO_RULE_GRACE_HOURS` (3) late still runs). Per computer: each core has its own `rituals.json`. A rule's turn is read-only whatever the access setting (`Butler.rule`): reads, read-only shell, `send_to_phone`, and Write only into `$TMPDIR/alfredo-reports`. Alfred edits `rituals.json` by voice without asking. Edits broadcast `rituals {items}`; `user`/`turn_end` carry `rule`. Tests: `test_schedule.py` |
| `core/alfredo/reminders.py` | Reminders: plain alarms with words, rung by the core itself (no Claude turn, no cost) as a `reminder` event on every screen and the phone, with Done / Snooze. One-off or repeating (`every` hour/day/week/month/year, `n`, `days`, `until`; wall-clock in the setter's IANA `tz`). `where`: null rings everywhere, else `"phone"` and/or computer ids; the `reminder` event carries `here` (this computer's windows sound) and `phone`. A computer that isn't a target and isn't relaying for the phone leaves the ring (and `fired`) to the target. `reminders.json` holds every reminder of every linked computer; `computer.json` is this computer's id/name. A missed one-off rings late marked missed; a repeat more than `ALFREDO_REMINDER_GRACE_MINUTES` (120) late is skipped. Late rings wait for the first sync so another computer's ring isn't repeated. Claude manages them with the in-process tools `reminders_list`/`reminder_add`/`reminder_change`/`reminder_delete` (never ask; a daily rule may only list). Tests: `test_reminders.py` |
| `core/alfredo/peers.py` | Linked computers, for syncing reminders without Claude or a central server. Link = one exchange: B makes a code (`/api/peers/invite`), A is given B's address + code (`/api/peers/link`), A calls B's `/api/peers/accept` with a key it made for B; B answers with its key for A. Keys of kind `computer` open only `/api/reminders/sync` and `/api/peers/forget` (`_device(peer=True)`), never Alfred itself. Every `ALFREDO_SYNC_SECONDS` (30) and right after a change, each core swaps its whole list with each peer; per reminder the newer `updated` wins, `fired`/`acked` take the max, deletes are tombstones (purged after 30 days). `peers.json` 0600. The phone's "Link all my computers" (Reminders drawer) links every pair it's paired with |
| `core/alfredo/agents.py` | Alfreds working together over the link. Alfred hands a task to another computer with `agent_task` (also `agents_list`, `agent_tasks`, `agent_message`, `agent_stop`; never ask, a delegated task can't delegate on). The receiving core runs it as its own conversation: a separate `Butler(state_file=tasks/<id>.state.json, task=...)` beside the person's, under that computer's own access setting; at most `ALFREDO_MAX_TASKS` (2) at once; idle task processes stop after 10 min and resume on a message. The asking core mirrors it by polling (`/api/peer/tasks/<id>?since=`), shows each step live (`task`, `task_event` events), and when a task it handed over finishes, the main Butler gets a short read-only `notice` turn to tell the person. Go-aheads: task approvals go on the main sheet and the phone (tagged `task`); a linked computer may relay a go-ahead for normal-risk steps only, high-risk needs a device paired with the computer doing it. Files a task sends reach the phone directly; the asking side fetches them through `/api/files/<task>~<file>`. Records in `tasks/<id>.json`, last 60 kept. Tests: `test_agents.py` |
| `android/.../Reminders.java` | Phone side of reminders: `Reminders` channel (alarm sound), one notification per ring keyed by reminder id + occurrence (whichever computer, or the phone's own alarm, brings it first), Done / Snooze to the computer it came from or any other. The phone also sets its own exact alarm for each reminder's next time (refetches `/api/reminders` when `/api/events` reports a new `reminders_rev`), so reminders ring with every computer off. Snooze with no computer reachable is kept on the phone |
| `core/alfredo/voice.py` | Alfred's own ears and voice, all on the PC: Whisper (`faster-whisper`, model `small`, int8 on CPU) hears, Piper speaks (`en_GB-alan-medium`, `fa_IR-gyro-medium`). Language is chosen between fa and en only. Models load on first use and unload after 15 idle minutes (~1.2 GB). `/api/voice`, `/api/hear` (raw audio body), `/api/speak` (`{text, lang?}` → WAV). The screens fall back to the device's own speech when these are missing. Tests: `core/tests/test_voice.py` |
| `core/alfredo/watch.py` | Watchdog (cluster + disks every `ALFREDO_WATCH_SECONDS`), morning briefing at `ALFREDO_BRIEF_AT`, project list |
| `ui/panels.js` | Activity and cost, Projects, What Alfred knows, Devices, quick-button editor |
| `android/.../AlfredoService.java` | Foreground service with one long-poll thread per paired computer (`/api/events`) into notifications (subtext = computer name when several; approve from the shade goes to that computer; tapping opens the app on it), boot receiver, Quick Settings tile, home widget |
| Phone: local network | Android 17+ blocks apps from the VPN's own subnet (the Mac at 192.168.100.199 beside the phone's .200) without `ACCESS_LOCAL_NETWORK`; the app declares and requests it at start. Computers behind the router (172.20.x) never needed it |
| Phone: several computers | `ui/computers.js`. Config `{computers: [{id, name, server, token}], current, server, token}`; `server`/`token` are always the one in use. The bar shows a chip with the current computer and its connection light (amber dot when another computer waits for a decision, polled every 45 s from `/api/events`). Tapping it opens the switcher sheet: each computer with live status from `/api/health`, tap to switch in place (no reload), Edit to rename/remove, Add a computer = address (checked live, named from `host`), 6-digit code, name |
| `ui/` | The one interface, used by both apps. `drop.js` is the mercury drop (canvas). No build step. |
| `android/` | Java WebView shell: serves `ui/` from the APK at `http://alfredo.local/`, adds native speech, TTS, vibration through `window.AlfredoNative` |
| `linux/` | `install.sh`, the systemd user unit, the `.desktop` entry, `alfredo-window` (launcher), `alfred-app`: native app (system Python, GTK 3 + WebKitGTK 4.1, app id `app.alfredo.Alfred`, one window). Desktop mode plus a bridge, `window.AlfredDesktop` (`save`/`open`/`reveal`/`list`/`folder`): files save into `~/Downloads/Alfred` and open from the file card or the Downloads drawer; links out open in the default browser; mic allowed, other permissions denied. Falls back to a Chrome app window if WebKitGTK is missing or `ALFREDO_CHROME=1` |
| `macos/` | `install.sh`, the launchd agent (`com.alfredo.core`), `Alfred.swift`: native app (AppKit + WKWebView, desktop mode; replaces the page's `SpeechRecognition` with Apple's speech recognizer). Install compiles it with `swiftc` into `~/Applications/Alfred.app`. `alfredo-window` is a Chrome fallback |
| `macos/vpn-guard` + `core/alfredo/gate.py` | VPN gate (Mac): agent `com.alfredo.vpn` keeps the Mac awake (`caffeinate`), checks OpenVPN Connect holds a tunnel to `live.vayudev.ir:1209`, restarts Connect if it stays down, writes `~/.config/alfredo/vpn.json`. With `ALFREDO_VPN_STATUS` set, the core fails closed (503 on `/api/*`, WS close 4503, interrupts the turn) and Alfred.app covers itself. Tests: `core/tests/test_gate.py` |

## Rules that matter

- Read-only tools and plainly read-only shell commands run freely (`is_read_only_command` in
  `brain.py`). Everything else waits for a person to tap "Run it". Keep that gate strict; add
  tests for any command pattern you allow.
- `setting_sources=[]`: Alfred loads none of the user's Claude Code settings, hooks or plugins.
- `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`: the engine's own memory stays off (it wrote outside Alfred's
  view without asking). Alfred's memory is `~/.config/alfredo/memory.md`, auto-allowed to edit.
- Access setting (`settings.json`, menu "Access", `/api/access`): `full` never asks, `risky` asks only for
  high-risk actions, `ask` asks for every change. Everything is audited either way.
- High-risk approvals need press-and-hold in the app and can't be approved from a notification.
  Notification actions require an unlocked phone.
- On the Mac, Alfred works only while OpenVPN is connected to the live server. Keep the gate fail-closed.
- State lives in `~/.config/alfredo/` (`devices.json`, `desktop.token` 0600, `state.json`).
- Design: a heads-up display in a dark workshop (inspired by film AI HUDs, original artwork only).
  Deep glass `#03070C`, text `#E3F5FF`, HUD cyan `--lens #4FD8FF` for rings, focus and live states,
  signal yellow `#F4C430` only for "needs your decision" (the core's rings turn amber too).
  Unbounded (wide) for the wordmark, greeting, readouts and panel titles; Vazirmatn (Latin + Persian)
  for everything else. The bold thing is the core: the glass drop (`drop.js`) inside SVG rings
  (`.core` in `index.html`) that turn at their own speeds and react to `body[data-state]`
  (idle/listening/thinking/speaking/attention). Under it, `.hud` readouts show only real data
  (time, cluster nodes/pods from `/api/status`, last check). Background: a faint blueprint grid.
  Ember trim (`--ember #FF5A2C`, `--ember-2 #FF8A3D`): thin red-orange lines only (two core arcs,
  two frame corners, wordmark underline, bar tab, a readout divider, input corner). Never a fill
  or a dot, and the core's ember arcs hide in the attention state, so amber/red keep their meaning.
  On phones the core docks into the top bar as a 38px talk button once a conversation exists.
  Tool calls are one-line `.act` cards with a status light (`running`/`done`/`failed`, tap to
  expand); `body.is-busy` runs a light along the bar's hairline; bar and dock are frosted glass.
- Internal ids stay `alfredo` (paths, package, service).

## Run and build

- Core: `systemctl --user restart alfredo` (logs: `journalctl --user -u alfredo -f`).
- Window: `linux/alfredo-window`.
- macOS: `macos/install.sh`; restart with `launchctl kickstart -k gui/$(id -u)/com.alfredo.core`,
  logs in `~/Library/Logs/alfredo.log`; rerun `install.sh` after changing `Alfred.swift`.
- Android: `cd android && JAVA_HOME=~/.local/jdk/jdk-21* ./gradlew --offline assembleDebug`,
  then `~/Android/Sdk/platform-tools/adb install -r app/build/outputs/apk/debug/app-debug.apk`.
- Phone app updates: the Linux PC pulls, builds `assembleDebug` (same debug key as the installed app, so it installs over it) and Alfred sends `app-debug.apk` to the phone with `send_to_phone`. `versionCode` counts up per build.
- Phone over USB for testing: `adb reverse tcp:47900 tcp:47900` and use `http://127.0.0.1:47900`.
- Tests: `cd core && .venv/bin/python -m pytest -q` (the venv is uv-made: install with `uv pip install --python .venv/bin/python -e '.[voice,dev]'`).
- Voice models live in `~/.config/alfredo/`: Piper voices in `voices/` (`<name>.onnx` + `.onnx.json` from
  huggingface.co/rhasspy/piper-voices), Whisper in `models/whisper/` (downloaded once by
  `WhisperModel("small", download_root=...)`; the core loads it with `local_files_only`).
  Override with `ALFREDO_WHISPER_MODEL`, `ALFREDO_VOICE_EN`, `ALFREDO_VOICE_FA`.
- Recording: browsers use `MediaRecorder`; the Android app records natively (Opus/OGG) because its page
  origin `http://alfredo.local` is not a secure context, then hands the audio to the page (`__alfredo.recorded`).

## WebSocket protocol

Client → core: `say {text, cid, voice}`, `approve {id, allow}`, `interrupt`, `reset`.
Core → clients: `hello`, `user`, `delta`, `text`, `tool`, `tool_result`, `approval {risk, context}`,
`approval_closed {by}`, `status`, `turn_end {text, cid, rule?}`, `rituals {items}`, `reminder {id, text, occurrence, when, missed, repeat, from}`, `reminders {items, rev}`, `task {task}`, `task_event {task, entry}`, `alert {level, text, kind}`, `account {active, accounts}`, `usage {active, accounts[].usage}`, `error`, `cleared`.

HTTP (Bearer token): `/api/events?since=&wait=` (long-poll of approval/turn_end/alert/reminder, plus `reminders_rev`), `/api/approve`,
`/api/say`, `/api/activity`, `/api/status`, `/api/brief`, `/api/projects`, `/api/memory` GET/PUT,
`/api/rituals` GET/PUT, `/api/reminders` GET/POST `{text, at, repeat?, tz?}`, `/api/reminders/{id}` PUT, `/api/reminders/{id}/done|snooze|delete` POST, `/api/peers` GET, `/api/peers/invite|link` POST, `/api/peers/{id}/remove` POST, (computer keys only) `/api/reminders/sync`, `/api/peers/forget`, `/api/peer/info`, `/api/peer/tasks` POST, `/api/peer/tasks/{id}` GET `?since=`, `/api/peer/tasks/{id}/say|stop|approve`, `/api/peer/files/{task}/{file}`, (no key, one-time code) `/api/peers/accept`, `/api/agents` GET, `/api/agents/tasks` POST `{to, task, title?}`, `/api/agents/tasks/{id}` GET `?since=`, `/api/agents/tasks/{id}/say|stop|approve` POST, `/api/usage?force=1`, `/api/accounts`, `/api/accounts/active` POST `{name}`, `/api/accounts/login` GET/POST `{name}`, `/api/accounts/login/code` `{code}`, `/api/accounts/login/cancel`, `/api/accounts/remove` (PC only), `/api/upload` (raw body, `X-Filename`, 15 MB), `/api/devices`, `/api/devices/{id}/revoke` (PC only).
