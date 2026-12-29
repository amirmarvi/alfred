#!/usr/bin/env bash
# Puts hub/ from this checkout on the server: backs up, checks, swaps, tests, and goes back by itself if it isn't healthy.
#
#   packaging/deploy-hub.sh <commit>     <commit>: what the server is expected to run now. If its files differ from
#                                        that, someone changed them there: nothing is touched, and it says which.
#
# One SSH connection (it asks for the password if there's no key). Server: ALFRED_HUB_SSH, default root@82.115.21.209.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BASE="${1:?usage: $0 <commit the server runs now>}"
SSH_TO="${ALFRED_HUB_SSH:-root@82.115.21.209}"
FILES="hub.py billing.py i18n.py relay.py crew.py Dockerfile"
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/new"
for f in $FILES; do cp "$ROOT/hub/$f" "$STAGE/new/"; done
cp -r "$ROOT/hub/static" "$STAGE/new/static"
for f in $FILES; do
  if git -C "$ROOT" cat-file -e "$BASE:hub/$f" 2>/dev/null; then
    echo "$(git -C "$ROOT" show "$BASE:hub/$f" | sha256sum | cut -d' ' -f1)  $f"
  fi
done > "$STAGE/expected"
cat > "$STAGE/remote.sh" <<'REMOTE'
set -euo pipefail
IN="$(cd "$(dirname "$0")" && pwd)"; SRV="${SRV:-/srv/alfred-hub}"; BOX=alfred-hub-hub-1
cd "$SRV"
if ! sha256sum -c --quiet "$IN/expected"; then
  echo "STOPPED: the files above differ from the expected version. Nothing was changed."; exit 3
fi
healthy() { for _ in $(seq 1 20); do curl -fsS -m 3 http://127.0.0.1:8020/healthz >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
B="$SRV/backup/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$B"; chmod 700 "$SRV/backup" "$B"
cp -a hub.py billing.py i18n.py relay.py Dockerfile docker-compose.yml static "$B/"
[ ! -f crew.py ] || cp -a crew.py "$B/"
docker exec -i "$BOX" python - <<'PY'
import sqlite3
a, b = sqlite3.connect("/data/hub.db"), sqlite3.connect("/data/hub-backup.db")
a.backup(b); ok = b.execute("PRAGMA integrity_check").fetchone()[0]; b.close()
assert ok == "ok", ok
PY
mv data/hub-backup.db "$B/hub.db"
echo "Backup: $B"
back() {
  echo "Going back to the old version..."
  for f in hub.py billing.py i18n.py relay.py Dockerfile; do cp -a "$B/$f" .; done
  if [ -f "$B/crew.py" ]; then cp -a "$B/crew.py" .; else rm -f crew.py; fi
  cp -a "$B/static/." static/
  docker compose up -d --build && healthy && echo "The old version is running again." || echo "STILL DOWN: look at 'docker logs $BOX'."
  exit 1
}
cp -r "$IN/new/." .
docker compose up -d --build || back
healthy || back
[ "$(curl -s -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:8020/api/crew/send)" = 401 ] || back
echo "DONE: the hub is healthy and the crew's mailbox answers."
REMOTE
tar czf - -C "$STAGE" . | ssh -o ConnectTimeout=15 "$SSH_TO" 'D=$(mktemp -d); tar xzf - -C "$D"; bash "$D/remote.sh"; R=$?; rm -rf "$D"; exit $R'
