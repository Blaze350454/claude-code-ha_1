# Host deploy scripts (VM `brakka@192.168.2.151`)

These live on the HA VM's host filesystem (`/home/brakka/`), **not** in this
repo's deploy path, so HA never loads them. This file is the version-controlled
record of them. See [DEPLOY.md](../DEPLOY.md) for the deploy flow.

Last captured / revised: **2026-12-27**.

## crontab (`crontab -l`, user `brakka`)

```cron
0 2 * * * /home/brakka/backup-ha.sh
5,20,35,50 * * * * /home/brakka/pull-ha.sh
*/15 * * * * /usr/bin/python3 /home/brakka/ha_auto_update/ha_auto_update.py >/dev/null 2>&1
```

The VM's clock is UTC. All three jobs share one lock (`~/ha_auto_update/lock`), so they never overlap.

- `backup-ha.sh` (02:00): commits settings changed in the HA UI, then syncs with GitHub.
- `pull-ha.sh` (every 15 min): auto-deploy.
- `ha_auto_update.py`: daily from 10:00 Halifax time. Installs HA bug-fix releases and
  card/integration updates. Monthly releases, major versions and device firmware only send a
  notification. It undoes the update and pauses itself if HA is not healthy afterwards.
- `ha_backup_helpers.sh` was retired 2026-12-27: `backup-ha.sh` already covers those files.

Supporting files: `ha-alert.sh` (phone alert, with a second route for when HA is down) and
`secret_guard.py` (blocks a backup that looks like it contains a credential).

## `/home/brakka/pull-ha.sh`

```bash
#!/bin/bash
# Auto-pull HA config from GitHub and restart HA, but only when it matters. Cron, every 15 min.
#   * No restart when the new commits touch only CI / docs / git metadata.
#   * Restart waits while irrigation is busy, up to about 1 h, then goes ahead.
#   * If HA is up but irrigation cannot be read (bad token, missing entity), the restart waits
#     until it can, and an alert goes out. If HA is down, it restarts: the pull may be the fix.
#   * Repeated pull failures send an alert after 1 h, then once a day, and one when it recovers.
# Log: ~/pull.log. Master copy: Agentic OS\tools\ha_vm\pull-ha.sh
set -euo pipefail

CONFIG_DIR=$HOME/homeassistant/.config
LOG=$HOME/pull.log
DEFER_FILE=$HOME/.pull-ha.deferred
BLIND_FILE=$HOME/.pull-ha.blind
FAIL_FILE=$HOME/.pull-ha.failures
MAX_DEFERS=4

log() { echo "$(date): $*" >> "$LOG"; }
count() { local n; n=$(cat "$1" 2>/dev/null || echo 0); echo $((n + 1)) > "$1"; echo $((n + 1)); }
alert() { "$HOME/ha-alert.sh" "$1" "$2" || true; }

# Shared with ha_auto_update.py and backup-ha.sh, so they never overlap.
mkdir -p "$HOME/ha_auto_update"
exec 9>>"$HOME/ha_auto_update/lock"
flock -n 9 || exit 0

cd "$CONFIG_DIR"
before=$(git rev-parse HEAD)
if ! git pull --rebase --quiet origin main 2>>"$LOG"; then
    git rebase --abort 2>/dev/null || true
    log "git pull failed"
    n=$(count "$FAIL_FILE")
    if [ $((n % 96)) -eq 4 ]; then
        alert "HA config updates are blocked" "git pull has failed $n times in a row on the HA VM. New config is not reaching Home Assistant. See pull.log."
    fi
    exit 1
fi
if [ "$(cat "$FAIL_FILE" 2>/dev/null || echo 0)" -ge 4 ]; then
    alert "HA config updates work again" "git pull on the HA VM succeeded."
fi
rm -f "$FAIL_FILE"
after=$(git rev-parse HEAD)

pending=0
[ -f "$DEFER_FILE" ] && pending=1
if [ "$before" != "$after" ]; then
    if git diff --name-only "$before" "$after" | grep -qvE '^(ci/|\.github/|.*\.md$|\.gitignore$|\.yamllint.*$)'; then
        pending=1
        [ -f "$DEFER_FILE" ] || echo 0 > "$DEFER_FILE"
    elif [ "$pending" = 0 ]; then
        log "pulled ${before:0:7}..${after:0:7} - non-runtime only (CI/docs), no restart"
    fi
fi
[ "$pending" = 1 ] || exit 0

reply=$(curl -s -m 5 -w '\n%{http_code}' -H "Authorization: Bearer $(cat "$HOME/.ha_token" 2>/dev/null)" \
    http://localhost:8123/api/states/input_text.tent_irrigation_status 2>/dev/null) || true
code=${reply##*$'\n'}
status=$(sed -n 's/.*"state": *"\([^"]*\)".*/\1/p' <<<"$reply" | head -1)

if [ "$code" = 000 ] || [ -z "$code" ]; then
    status="HA not answering"
elif [ "$code" != 200 ] || [ -z "$status" ] || [ "$status" = unavailable ] || [ "$status" = unknown ]; then
    n=$(count "$BLIND_FILE")
    log "restart pending (HEAD ${after:0:7}) but irrigation status unreadable (HTTP $code, '$status') - waiting [$n]"
    if [ $((n % 96)) -eq 4 ]; then
        alert "HA restart is on hold" "New config is waiting, but the HA VM cannot read the irrigation status (HTTP $code), so it will not restart Home Assistant. The access token may need replacing."
    fi
    exit 0
elif [ "$status" != Idle ] && [ "$(cat "$DEFER_FILE")" -lt "$MAX_DEFERS" ]; then
    n=$(count "$DEFER_FILE")
    rm -f "$BLIND_FILE"
    log "restart pending (HEAD ${after:0:7}) but irrigation busy ($status) - deferring [$n/$MAX_DEFERS]"
    exit 0
fi

rm -f "$BLIND_FILE"
log "pulled up to ${after:0:7} - restarting HA (status=$status)"
if docker restart -t 240 homeassistant >> "$LOG" 2>&1; then
    rm -f "$DEFER_FILE"
    log "HA restart ok"
else
    log "HA restart FAILED"
    alert "HA restart failed" "docker could not restart Home Assistant after a config update. See pull.log."
    exit 1
fi
```

## `/home/brakka/backup-ha.sh`

```bash
#!/bin/bash
# Nightly: commit settings changed in the HA UI, then sync with GitHub (a PUBLIC repo).
# Commits BEFORE pulling: git refuses to pull --rebase over uncommitted changes.
# Refuses, and alerts, when the change looks wrong for a public repo: secret-shaped text, many
# files, or a big file (2026-12-16: 304 printer files were published this way).
# Log: ~/backup.log. Master copy: Agentic OS\tools\ha_vm\backup-ha.sh
set -euo pipefail

CONFIG_DIR=$HOME/homeassistant/.config
LOG=$HOME/backup.log
MAX_FILES=40
MAX_BYTES=2000000

log() { echo "$(date): $*" >> "$LOG"; }
fail() {
    trap - ERR
    log "FAILED: $*"
    "$HOME/ha-alert.sh" "HA config backup failed" "$* See backup.log on the HA VM." || true
    exit 1
}
trap 'fail "Unexpected error on line $LINENO."' ERR

mkdir -p "$HOME/ha_auto_update"
exec 9>>"$HOME/ha_auto_update/lock"
flock -w 1800 9 || fail "Another update job held the lock for 30 minutes."

cd "$CONFIG_DIR"
git add -A
if ! git diff --cached --quiet; then
    refuse() { git reset -q; fail "Nothing was published: $*"; }
    n=$(git diff --cached --name-only | wc -l)
    [ "$n" -le "$MAX_FILES" ] || refuse "$n files changed at once."
    while IFS= read -r -d '' f; do
        [ "$(git cat-file -s ":$f")" -le "$MAX_BYTES" ] || refuse "$f is very large."
    done < <(git diff --cached --name-only --diff-filter=d -z)
    python3 "$HOME/secret_guard.py" --staged >> "$LOG" 2>&1 || refuse "a change looks like it contains a password or key."
    git commit -q -m "Auto backup $(date '+%Y-%m-%d %H:%M')" >> "$LOG" 2>&1
fi

upstream=$(git rev-parse origin/main)
if ! git pull --rebase origin main >> "$LOG" 2>&1; then
    git rebase --abort 2>/dev/null || true
    fail "Could not combine local changes with GitHub."
fi
# pull-ha.sh only sees commits it pulled itself, so hand it any that arrived here.
if git diff --name-only "$upstream" origin/main | grep -qvE '^(ci/|\.github/|.*\.md$|\.gitignore$|\.yamllint.*$)'; then
    [ -f "$HOME/.pull-ha.deferred" ] || echo 0 > "$HOME/.pull-ha.deferred"
fi
if [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ]; then
    log "No changes to backup"
else
    git push origin HEAD:main >> "$LOG" 2>&1 || fail "git push was refused."
    log "Backup completed successfully"
fi
```

## `~/.ha_token` (lets the jobs read irrigation status and send alerts)

A long-lived access token (HA > profile > Security), `chmod 600`. Not in git. If it stops
working, restarts wait and an alert goes out through the second route. Recreate:

```bash
# on the VM:
read -rs t && printf '%s' "$t" > ~/.ha_token && chmod 600 ~/.ha_token && unset t
```

## Restore the previous versions (if a change misbehaves)

```bash
# on the VM:
cp ~/pull-ha.sh.bak.20261227 ~/pull-ha.sh
cp ~/backup-ha.sh.bak.20261227 ~/backup-ha.sh
```
