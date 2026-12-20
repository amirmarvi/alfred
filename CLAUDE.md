# Alfredo

A voice butler from the next century, named after a pasta sauce. Alfredo runs
Claude (through the Claude Agent SDK and the user's Claude Code login) on this
Linux PC, and the user talks to it from an Android phone or a window on the PC.

## Layout

| Path | What |
|---|---|
| `core/alfredo/server.py` | FastAPI on port 47900: static UI, `/ws` WebSocket, pairing API |
| `core/alfredo/brain.py` | `Butler`: one long Claude conversation shared by every screen; the approval gate |
| `core/alfredo/auth.py` | Device tokens (only SHA-256 digests stored) and one-time 6-digit pairing codes |
| `ui/` | The one interface, used by both apps. `drop.js` is the mercury drop (canvas). No build step. |
| `android/` | Java WebView shell: serves `ui/` from the APK at `http://alfredo.local/`, adds native speech, TTS, vibration through `window.AlfredoNative` |
| `linux/` | `install.sh`, the systemd user unit, the app window launcher, the `.desktop` entry |

## Rules that matter

- Read-only tools and plainly read-only shell commands run freely (`is_read_only_command` in
  `brain.py`). Everything else waits for a person to tap "Run it". Keep that gate strict; add
  tests for any command pattern you allow.
- `setting_sources=[]`: Alfredo loads none of the user's Claude Code settings, hooks or plugins.
- State lives in `~/.config/alfredo/` (`devices.json`, `desktop.token` 0600, `state.json`).
- Design: porcelain fog `#E6E8EE`, graphite `#1C1F2B`, amber `#E8A33D` only for "needs your
  decision". Unbounded for Alfredo's greeting, Vazirmatn (Latin + Persian) for everything else.
  The drop is the one bold thing; keep the rest quiet.

## Run and build

- Core: `systemctl --user restart alfredo` (logs: `journalctl --user -u alfredo -f`).
- Window: `linux/alfredo-window`.
- Android: `cd android && JAVA_HOME=~/.local/jdk/jdk-21* ./gradlew --offline assembleDebug`,
  then `~/Android/Sdk/platform-tools/adb install -r app/build/outputs/apk/debug/app-debug.apk`.
- Phone over USB for testing: `adb reverse tcp:47900 tcp:47900` and use `http://127.0.0.1:47900`.

## WebSocket protocol

Client → core: `say {text, cid, voice}`, `approve {id, allow}`, `interrupt`, `reset`.
Core → clients: `hello`, `user`, `delta`, `text`, `tool`, `tool_result`, `approval`,
`approval_closed`, `status`, `turn_end {text, cid}`, `error`, `cleared`.
