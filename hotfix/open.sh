#!/usr/bin/env bash
# Wake the engine and open the app only once it is really answering.
#   open.sh <app folder> <app name>
APP=${1:?usage: open.sh <app folder> <app name>}
NAME=${2:-}
[ -f "$APP/engine.env" ] || { echo "ERROR: no app in $APP"; exit 1; }
. "$APP/engine.env"          # PD_PORT, PD_L
t() { if [ "${PD_L:-en}" = es ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
printf '\033[2J\033[H\n\n   %s\n' "$(t "Starting $NAME..." "Iniciando $NAME...")"
# Keeps Termux's notification up, so Android does not freeze it while the browser is in front. Every tap asks again.
termux-wake-lock >/dev/null 2>&1
own=; ! command -v setsid >/dev/null || own=setsid        # its own session: closing this screen must not stop it
($own nohup bash "$APP/engine.sh" "$APP" >> "$APP/engine.log" 2>&1 < /dev/null &)
end=$((SECONDS + ${PD_OPEN_WAIT:-20}))
until curl -fs -m 2 -o /dev/null "http://127.0.0.1:$PD_PORT/api/health" 2>/dev/null; do
    if ((SECONDS >= end)); then
        printf '\n   %s\n' "$(t "It is taking longer than usual. Wait a moment and open the app again." \
            "Está tardando más de lo normal. Espera un momento y abre la app otra vez.")"
        exit 1
    fi
    sleep 0.3
done
# Inside the Android app the app shows the page itself; a browser would open Chrome.
[ -f "$HOME/.pocketeditor/firstrun.sh" ] || termux-open-url "http://localhost:$PD_PORT"
