#!/bin/bash
# Inside Ubuntu, started by the engine: continue a render that was cut off, then keep the panel running (this process
# stays, so Ubuntu stays open). The editor's chat is started by the panel when there is something to tell it.
H=$(cd "$(dirname "$0")/.." && pwd)
. "$H/setup/config.sh"
export PORT=${PD_PORT:-$CFG_PORT} PD_APP=1 PD_APP_DIR=${PD_APP_DIR:-$CFG_TERMUX/home/$CFG_APPDIR_NAME}
export PATH="$HOME/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
vpy=$CFG_VENV/bin/python
# an update that was cut off is undone first
[ ! -f "$H/updates/journal.json" ] || timeout 900 python3 "$H/updates/runner.py" recover >> "$H/updates/update.log" 2>&1
# an older install is brought up to date once, before anything uses its folders
timeout 300 python3 "$H/migrate.py" >> "$H/review/server.log" 2>&1
if [ -x "$vpy" ] && [ -f "$H/jobs.py" ]; then (cd "$H" && timeout 60 "$vpy" -I jobs.py resume >> "$H/review/server.log" 2>&1 &); fi
# developer phones only (the file dev-updates exists): newest files from the maker's GitHub, before the panel starts
[ ! -f "$H/dev-updates" ] || timeout 60 python3 "$H/devupdate.py" >> "$H/review/server.log" 2>&1
# and every 3 minutes while it runs (the panel restarts itself when a new version of it arrives)
[ ! -f "$H/dev-updates" ] || (while sleep 180; do timeout 60 python3 "$H/devupdate.py" >> "$H/review/server.log" 2>&1; done &)
if pgrep -f "bash $H/review/panel.sh" >/dev/null; then      # an older panel (started by the chat) hands over
    pkill -f "bash $H/review/panel.sh"; pkill -f "python3 $H/review/server.py"; sleep 1
fi
# after any update: the health check, once the panel is up
if [ -x "$vpy" ]; then (sleep 5; timeout 600 "$vpy" "$H/healthcheck.py" --if-updated >> "$H/review/server.log" 2>&1 &); fi
# tools the first video can do without: downloaded in the background, carried on here if Android stopped them
if [ -f "$H/logs/setup-ok" ]; then (nice -n 15 bash "$H/setup/setup.sh" --extras >> "$H/logs/extras.log" 2>&1 &); fi
exec bash "$H/review/panel.sh"
