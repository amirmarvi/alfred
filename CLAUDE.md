# Alfred

A voice butler in the Batman mood: Alfred, keeper of the cave. Alfred runs
Claude (through the Claude Agent SDK and the user's Claude Code login) on this
Linux PC, and the user talks to it from an Android phone or a window on the PC.

## Layout

| Path | What |
|---|---|
| `core/alfredo/server.py` | FastAPI on port 47900: static UI, `/ws` WebSocket, pairing API |
| `core/alfredo/brain.py` | `Butler`: one long Claude conversation shared by every screen; the approval gate |
| `core/alfredo/auth.py` | Device tokens (only SHA-256 digests stored), one-time 6-digit pairing codes, revoke |
| `core/alfredo/guard.py` | Risk of an action (`high` for kubectl/helm/rm -rf/sudo/...) and the current kube context |
| `core/alfredo/brain.py` `send_to_phone` | In-process MCP tool: copies a file to `~/.config/alfredo/outbox/<id>/`, emits a `file` event (card in the chat). `/api/files/<id>` serves it to paired devices; Android saves it to Downloads/Alfred via MediaStore and opens it. Refuses Alfred's own config dir. Tests: `core/tests/test_send_file.py` |
| `core/alfredo/accounts.py` | Claude accounts: `default` (this computer's login), `login` (full `claude auth login` into `~/.config/alfredo/accounts/<id>/` = `CLAUDE_CONFIG_DIR`; its `projects` links to `~/.claude/projects` so switching resumes the same session), legacy `token` (setup-token, can't read usage). `accounts.json` 0600, never sent to screens. CLI: `python -m alfredo.accounts list|use|remove`. Tests: `test_accounts.py`, `test_usage.py` |
| `core/alfredo/login.py` | Add an account from the app: `claude auth login --claudeai` in a pty with a fresh config dir, screens get only the link, Alfred types the pasted code then Enter separately (a long code is a paste; an Enter in the same burst is lost). Success = exit 0; notes the new keychain item (diff of `security dump-keychain` names). Uses the newest `claude` on PATH. Tests: `test_login.py` |
| `core/alfredo/usage.py` | Usage per account from `api.anthropic.com/api/oauth/usage` (same as `/usage`), reading each sign-in from the keychain or `.credentials.json`. Renews only Alfred's own non-active sign-ins (`platform.claude.com/v1/oauth/token`, written back). `/api/usage`, pushed as `usage` events every `ALFREDO_USAGE_SECONDS` (300) with alerts at 75/90/100%. Menu: Accounts and usage |
| `core/alfredo/records.py` | `audit.jsonl`, `usage.json` (daily cap `ALFREDO_DAILY_USD`), `memory.md`, `rituals.json` |
| `core/alfredo/schedule.py` | Daily rules: a quick button with `at` (`HH:MM`, local) and optional `days` (`mon`..`sun`) runs by itself once a day (`schedule.json` remembers runs; a rule saved after its time waits for tomorrow; up to `ALFREDO_RULE_GRACE_HOURS` (3) late still runs). Per computer: each core has its own `rituals.json`. A rule's turn is read-only whatever the access setting (`Butler.rule`): reads, read-only shell, `send_to_phone`, and Write only into `$TMPDIR/alfredo-reports`. Alfred edits `rituals.json` by voice without asking. Edits broadcast `rituals {items}`; `user`/`turn_end` carry `rule`. Tests: `test_schedule.py` |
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
`approval_closed {by}`, `status`, `turn_end {text, cid, rule?}`, `rituals {items}`, `alert {level, text, kind}`, `account {active, accounts}`, `usage {active, accounts[].usage}`, `error`, `cleared`.

HTTP (Bearer token): `/api/events?since=&wait=` (long-poll of approval/turn_end/alert), `/api/approve`,
`/api/say`, `/api/activity`, `/api/status`, `/api/brief`, `/api/projects`, `/api/memory` GET/PUT,
`/api/rituals` GET/PUT, `/api/usage?force=1`, `/api/accounts`, `/api/accounts/active` POST `{name}`, `/api/accounts/login` GET/POST `{name}`, `/api/accounts/login/code` `{code}`, `/api/accounts/login/cancel`, `/api/accounts/remove` (PC only), `/api/upload` (raw body, `X-Filename`, 15 MB), `/api/devices`, `/api/devices/{id}/revoke` (PC only).
