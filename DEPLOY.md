# Deploying HA Config Changes

This repo is the dev/backup layer for the live Home Assistant instance on the
Ubuntu VM at `192.168.2.151`. Flow:

```
Windows edit  →  git push  →  GitHub Actions validates  →  VM git pull  →  HA reload
```

## 1. Edit on Windows

Work in `D:\Claude\Projects\homeassistant-config\`. Standard git workflow.

```bash
git pull --rebase        # sync first — VM's 2 AM cron may have pushed
# ...edit files...
git add <files>
git commit -m "what changed"
git push
```

## 2. Watch CI

After push, check GitHub Actions: https://github.com/Blaze350454/claude-code-ha_1/actions

- **YAML Lint** must be green.
- **Home Assistant Config Check** must be green too. It runs
  `check_config --fail-on-warnings` against the full config in a HA container of
  the same YEAR.MONTH as the house (see `.github/workflows/validate.yml`; raise it
  right before a monthly update); CI secrets come from `ci/fake_secrets.yaml`
  and the workspace is mounted at `/config` so `allowlist_external_dirs` paths
  resolve. A red here is a real config error — investigate before deploying.

Do not deploy to the VM if either job failed.

## 3. Deploy to VM

**A cron auto-deploys for you.** `*/15 * * * * /home/brakka/pull-ha.sh`
runs every 15 min (at :05, :20, :35, :50): it `git pull`s, and **restarts HA only when warranted**:

- **No new commits** → nothing.
- **New commits touch only CI / docs / git metadata** (`ci/`, `.github/`,
  `*.md`, `.gitignore`, `.yamllint*`) → pulls, **no restart** (HA never loads
  those). So pushing a doc/CI-only change won't bounce HA.
- **New commits touch HA-loaded files** → `docker restart homeassistant`,
  unless a tent feed/flush is mid-cycle (`input_text.tent_irrigation_status`
  != `Idle`), in which case the restart is **deferred up to ~1 h** (4 cron
  ticks) so a deploy can't interrupt irrigation, then restarts regardless.

So after a `git push`, a runtime change goes live within ≤15 min on its own.
Log: `/home/brakka/pull.log`. If pulls keep failing
for an hour, your phone gets an alert.

The deferral needs a long-lived token to read HA's state. If the token is missing
or stops working, the restart **waits** and an alert goes out. To create or replace it:

```bash
# on the VM, paste a long-lived access token (HA → profile → create token):
printf '%s' 'YOUR_LONG_LIVED_TOKEN' > ~/.ha_token && chmod 600 ~/.ha_token
```

**Deploy now instead of waiting** for the next cron tick — SSH in and pull:

```bash
ssh brakka@192.168.2.151
cd ~/homeassistant/.config
git pull --rebase && docker restart homeassistant   # restart only if needed
```

⚠️ Because a runtime push restarts HA, **avoid pushing while a feed/flush is
running** (or rely on the deferral once the token is set).

## 4. Reload HA

Pick the lightest option that covers what you changed.

| Changed | Reload command |
|---|---|
| Automations only | Developer Tools → YAML → Reload Automations (UI) |
| Scripts only | Developer Tools → YAML → Reload Scripts |
| Template sensors | Developer Tools → YAML → Reload Template Entities |
| Packages / `configuration.yaml` / integrations | Full restart (below) |

Full restart from the VM:

```bash
docker restart homeassistant
```

Watch the logs for startup errors:

```bash
docker logs -f homeassistant
```

`Ctrl-C` to detach once you see `Home Assistant initialized` (or the error
you're hunting).

## 5. Rollback

If the deploy broke something, on the VM:

```bash
cd ~/homeassistant/.config
git log --oneline -5                  # find the last good commit
git reset --hard <good-commit-sha>
docker restart homeassistant
```

Then on Windows, revert the bad commit so GitHub and VM stay in sync:

```bash
git revert <bad-commit-sha>
git push
```

(Or `git reset --hard` locally and force-push — only if no one else has
pulled the bad commit yet.)

## Nightly auto-backup

`/home/brakka/backup-ha.sh` runs at 2 AM via cron. It:

1. `git add -A && git commit` — captures UI-edited state (dashboards, etc.). It refuses,
   and alerts, if a change looks like a credential, is very large, or touches many files.
2. `git pull --rebase` — picks up anything pushed from Windows during the day.
3. `git push` — sends VM-side changes back to GitHub.

Log: `/home/brakka/backup.log`.

If Windows and VM both edit the same file the same day, the 2 AM rebase
handles clean cases automatically. A true conflict will abort the backup
and send an alert to your phone — resolve manually on the VM.

## Things that are NOT in git

Per `.gitignore` on the VM:

- `secrets.yaml` — real secrets, never committed
- `home-assistant.log*`, `*.db`, `*.db-*` — runtime state
- `.storage/` except lovelace dashboards — HA-managed UI state
- `*.bak*`, `ogb_data/` — local scratch

Disaster recovery for those relies on the weekly Proxmox VM snapshot (3 AM
Sunday), not this repo.
