#!/usr/bin/env bash
# First install. Run in plain Termux (not inside Ubuntu):
#   bash <kit folder>/setup/bootstrap.sh
# It does the bare minimum in front of the user, opens the app in the browser, and does everything else in the background
# (--background). The user never needs Termux again: the app shows the install, the login and the rest.
# It asks for storage access, installs Ubuntu, tmux and Claude Code, puts the kit inside Ubuntu and makes the "pd" command.
# Safe to run again: finished steps are skipped. If Android closed Termux half way, run it again and it carries on.
#
# Settings (all optional):
#   PD_LANG=en|es         language of the messages (default: the phone's language)
#   PD_DISTRO=name        name of the Ubuntu to use or create (default: config.json)
#   PD_IMAGE=ubuntu:26.04 which Ubuntu to install
#   PD_KIT_REPO=url       git address of the kit, used only when this script is not inside the kit folder
#   PD_PORT=8080          the port the app uses (localhost only)
#   PD_TEST=1             test run: no pkg changes, no permission pop-up; use with PD_APP_DIR, PD_BIN_DIR and PD_RC

HERE_SETUP=$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd)
# Run on its own (not from inside a kit folder): download the kit first and start its copy.
if [ ! -f "$HERE_SETUP/config.sh" ]; then
    [ -n "${PD_KIT_REPO:-}" ] || { echo "ERROR: run this script from inside the downloaded kit folder."; exit 1; }
    command -v git >/dev/null || DEBIAN_FRONTEND=noninteractive pkg install -y git
    clone=$(mktemp -d) && git clone --depth 1 -- "$PD_KIT_REPO" "$clone/kit" && exec bash "$clone/kit/setup/bootstrap.sh" "$@"
    exit 1
fi
. "$HERE_SETUP/config.sh"
DISTRO=${PD_DISTRO:-$CFG_DISTRO}
IMAGE=${PD_IMAGE:-ubuntu:26.04}
KIT_REPO=${PD_KIT_REPO:-}
TEST=${PD_TEST:-0}
APP_DIR=${PD_APP_DIR:-$HOME/$CFG_APPDIR_NAME}
PORT=${PD_PORT:-$CFG_PORT}
BACKGROUND=0
BIN_DIR=${PD_BIN_DIR:-${PREFIX:-$CFG_TERMUX/usr}/bin}
RC_FILE=${PD_RC:-$HOME/.bashrc}
PROPS=${PD_PROPS:-$HOME/.termux/termux.properties}
[ -n "${PD_PROPS:-}" ] || [ -f "$PROPS" ] || [ ! -f "$HOME/.config/termux/termux.properties" ] || PROPS=$HOME/.config/termux/termux.properties
if [ "$TEST" = 1 ]; then PROPS=${PD_PROPS:-$APP_DIR/termux.properties}; fi   # a test never edits the real settings
BEAT=${PD_BEAT:-10}
# ---------------------------------------------------------------- language and messages
L=${PD_LANG:-}
if [ -z "$L" ]; then
    L=$(getprop persist.sys.locale 2>/dev/null)
    [ -n "$L" ] || L=$(getprop ro.product.locale 2>/dev/null)
    [ -n "$L" ] || L=${LANG:-en}
fi
case "$L" in es*) L=es ;; *) L=en ;; esac
t() { if [ "$L" = es ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
say() { printf '%s\n' "$*"; }
stop() {  # one plain sentence, then where the details are
    stop_claude
    rm -f "$APP_DIR/bootstrap-running"
    if [ "$BACKGROUND" = 1 ]; then      # the app shows the sentence and a "Try again" button
        state "$PHASE" "$1"
        say "ERROR: $1"
        rm -f "$APP_DIR/install-retry"
        local i
        for ((i = 0; i < 28800; i++)); do [ -f "$APP_DIR/install-retry" ] && break; sleep 3; done
        rm -f "$APP_DIR/install-retry" "$APP_DIR/background.pid"
        exec bash "${BASH_SOURCE[0]}" --background
    fi
    say ""
    say "ERROR: $1"
    say "$(t 'Details' 'Detalles'): $LOG"
    exit 1
}

# ---------------------------------------------------------------- step runner (progress + time limit)
N=0
TOTAL=9
CHILD=
trap 'stop_claude; [ -n "$CHILD" ] && kill -TERM "$CHILD" 2>/dev/null; rm -f "$APP_DIR/bootstrap-running"; say ""; say "$(t "Stopped. Run this again to continue." "Detenido. Ejecútalo otra vez para continuar.")"; exit 130' INT TERM

why() { printf '%s' "$(t "$1" "$2")" > "$WHY"; }   # a step can name its own reason

reason() {  # reason <exit code> <step's own English> <Spanish>
    local tail_
    tail_=$(tail -n 40 "$LOG.step" 2>/dev/null)
    if [ -s "$WHY" ]; then cat "$WHY"
    elif [ "$1" = 124 ] || [ "$1" = 137 ]; then
        t "This step took too long and was stopped; check your internet and run this again." \
          "Este paso tardó demasiado y se detuvo; revisa tu internet y ejecútalo otra vez."
    elif grep -qiE 'no space left|disk full|ENOSPC' <<<"$tail_"; then
        t "The phone ran out of space; free some space and run this again." \
          "El teléfono se quedó sin espacio; libera espacio y ejecútalo otra vez."
    elif grep -qiE 'could not resolve|temporary failure|network is unreachable|connection (timed out|refused|reset)|failed to (fetch|connect)|unable to connect|name resolution' <<<"$tail_"; then
        t "The internet connection failed; connect to Wi-Fi and run this again." \
          "Falló la conexión a internet; conéctate a Wi-Fi y ejecútalo otra vez."
    else t "$2" "$3"; fi
}

mark() { [ -z "${APP_DIR:-}" ] || printf '@%s %s %s\n' "$1" "$2" "$(date +%s)" >> "$APP_DIR/steps.log"; }   # read by the install screen

CLAUDE=
stop_claude() { [ -z "$CLAUDE" ] || kill -TERM "$CLAUDE" 2>/dev/null; CLAUDE=; }
claude_ahead() {   # start the Claude Code download now; its own step below checks it, and runs it again if this failed
    mark start step_claude
    timeout -k 10 1800 bash -c "set -eo pipefail; step_claude && mark done step_claude" </dev/null >"$APP_DIR/claude.log" 2>&1 &
    CLAUDE=$!
}

run_step() {  # run_step <limit s> <function> "Title" "Título" "Error." "Error en español."
    local limit=$1 fn=$2 start rc last line
    N=$((N + 1))
    say "[$N/$TOTAL] $(t "$3" "$4")  (max $(((limit + 59) / 60)) min)"
    [ "$BACKGROUND" != 1 ] || state base
    local tries=1
    while :; do
    : > "$WHY"; : > "$LOG.step"
    mark start "$fn"
    start=$SECONDS; last=$start
    timeout -k 10 "$limit" bash -c "set -eo pipefail; $fn" </dev/null >"$LOG.step" 2>&1 &
    CHILD=$!
    while kill -0 "$CHILD" 2>/dev/null; do
        sleep 1
        if ((SECONDS - last >= BEAT)); then
            last=$SECONDS
            line=$(tail -c 800 "$LOG.step" | tr '\r' '\n' | sed 's/\x1b\[[0-9;]*m//g' | grep -v '^[[:space:]]*$' | tail -n 1 | cut -c1-56)
            say "      ... $((SECONDS - start)) s  $line"
        fi
    done
    wait "$CHILD"; rc=$?
    CHILD=
    { echo "=== $fn: exit $rc after $((SECONDS - start)) s ($(date))"; cat "$LOG.step"; } >> "$LOG"
    [ "$rc" != 0 ] && [ "$tries" = 1 ] || break
    tries=2; say "      ... $(t 'trying once more' 'intentando una vez más')"
    done
    [ "$rc" = 0 ] || stop "$(reason "$rc" "$5" "$6")"
    mark done "$fn"
    say "      OK ($((SECONDS - start)) s)"
}

in_ubuntu() { proot-distro login "$DISTRO" -- bash -c "set -eo pipefail; export PATH=$CFG_UHOME/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin DEBIAN_FRONTEND=noninteractive; $1"; }
have_distro() { proot-distro list --quiet 2>/dev/null | grep -x -- "$DISTRO" >/dev/null; }
storage_ok() { ls "$CFG_STORAGE/" >/dev/null 2>&1; }

# ---------------------------------------------------------------- the steps
step_storage() {
    if storage_ok; then echo "storage access already allowed"; return 0; fi
    why "Android did not give $CFG_APP access to your files; run this again and tap Allow." \
        "Android no le dio a $CFG_APP acceso a tus archivos; ejecútalo otra vez y toca Permitir."
    [ "$TEST" = 1 ] && return 1
    echo "$(t 'Tap ALLOW on the Android screen that opens.' 'Toca PERMITIR en la pantalla de Android que se abre.')"
    echo y | termux-setup-storage
    until storage_ok; do sleep 2; echo "$(t 'waiting for you to tap Allow' 'esperando que toques Permitir')"; done
}

step_update() {
    if [ "$TEST" = 1 ]; then echo "test run: skipped"; return 0; fi
    pkg update -y
}

step_proot() {
    # Finish any package install that was cut off half way (Android closing Termux).
    [ "$TEST" = 1 ] || DEBIAN_FRONTEND=noninteractive dpkg --force-confold --configure -a
    if ! command -v proot-distro >/dev/null; then
        [ "$TEST" = 1 ] && return 1
        DEBIAN_FRONTEND=noninteractive pkg install -y -o Dpkg::Options::=--force-confold proot-distro
    fi
    # tmux keeps the chat running, so opening the app again brings the same one back.
    if ! command -v tmux >/dev/null; then
        if [ "$TEST" = 1 ]; then echo "test run: tmux is not installed"
        else DEBIAN_FRONTEND=noninteractive pkg install -y -o Dpkg::Options::=--force-confold tmux; fi
    fi
    why "proot-distro does not start; type: pkg upgrade -y  and then run this again." \
        "proot-distro no arranca; escribe: pkg upgrade -y  y ejecuta esto otra vez."
    proot-distro list --quiet >/dev/null
}

step_ubuntu() {
    # The marker exists only while an install started HERE is unfinished: such a half-installed Ubuntu is made again.
    local half=$APP_DIR/ubuntu-installing
    if [ -f "$half" ] && have_distro; then
        echo "removing the half-installed Ubuntu '$DISTRO'"
        proot-distro remove "$DISTRO"
    fi
    if have_distro; then echo "Ubuntu '$DISTRO' is already installed"
    else : > "$half"; proot-distro install --name "$DISTRO" "$IMAGE"; fi
    in_ubuntu 'grep -q "^ID=ubuntu" /etc/os-release'
    rm -f "$half"
}

step_tools() {
    in_ubuntu 'dpkg --configure -a
        apt-get -o Acquire::Retries=3 update
        apt-get -o Acquire::Retries=3 -o DPkg::Lock::Timeout=120 install -y curl git ca-certificates python3 python3-venv'
}

step_claude() {
    in_ubuntu 'c=$HOME/.local/bin/claude; if [ -x $c ] && $c --version; then echo "Claude Code is already installed"
        else curl -fsSL https://claude.ai/install.sh | bash; fi
        for f in $HOME/.bashrc $HOME/.profile; do
            grep -qF "\$HOME/.local/bin" "$f" 2>/dev/null || printf "\n# app PATH\nexport PATH=\"\$HOME/.local/bin:\$PATH\"\n" >> "$f"
        done
        $HOME/.local/bin/claude --version'
}

step_kit() {
    local new=$CFG_KITDL.new old=$CFG_KITDL.old
    if [ -n "$KIT_DIR" ]; then
        tar -C "$KIT_DIR" --exclude=__pycache__ --exclude=.git --exclude=.ntfy_topic --exclude=./jobs --exclude=./work --exclude=./updates -cf - . |
            in_ubuntu "rm -rf $new; mkdir -p $new; tar -xf - -C $new"
    elif [ -n "$KIT_REPO" ]; then
        printf -v q '%q' "$KIT_REPO"
        in_ubuntu "rm -rf $new; GIT_TERMINAL_PROMPT=0 git clone --depth 1 -- $q $new"
    else
        why "I can't find the kit files; run this script from inside the downloaded kit folder." \
            "No encuentro los archivos del kit; ejecuta este programa desde la carpeta del kit que descargaste."
        return 1
    fi
    in_ubuntu "test -f $new/kit.py; test -f $new/config.json; test -f $new/setup/launch.sh"
    in_ubuntu "export PREFIX=$(printf %q "${PREFIX:-}")
        PD_PORT=$PORT python3 $new/config.py render $new
        rm -rf $old
        if [ -e $CFG_KITDL ]; then mv $CFG_KITDL $old; fi
        mv $new $CFG_KITDL
        rm -rf $old
        mkdir -p $CFG_UHOME/.local/bin
        python3 $CFG_KITDL/config.py fill $CFG_KITDL/setup/launch.sh $CFG_UHOME/.local/bin/$CFG_LAUNCHER
        chmod 755 $CFG_UHOME/.local/bin/$CFG_LAUNCHER
        echo $L > $CFG_UHOME/.pd-lang"
}

step_firstrun() {
    # Answer Claude's theme and "trust this folder" screens ahead of time.
    in_ubuntu "python3 $CFG_KITDL/setup/prefill.py"
    # Let a tap on a link open it (off by default in Termux), for the login link. A choice already made stays.
    mkdir -p "$(dirname "$PROPS")"
    if grep -qE '^[[:space:]]*terminal-onclick-url-open[[:space:]]*[=:]' "$PROPS" 2>/dev/null; then
        echo "tap-to-open links: already set"
    else
        printf '\nterminal-onclick-url-open=true\n' >> "$PROPS"
    fi
    if [ "$TEST" != 1 ] && command -v termux-reload-settings >/dev/null; then termux-reload-settings || true; fi
}

step_command() {
    mkdir -p "$APP_DIR" "$BIN_DIR"
    cat > "$APP_DIR/pd.new" <<EOF
#!${PREFIX:-$CFG_TERMUX/usr}/bin/bash
# "pd" opens the app. With words after it (pd list, pd login ...) it is still proot-distro's own pd.
DISTRO=$(printf %q "$DISTRO")
APP=$(printf %q "$APP_DIR")
PD_L=$L
NAME=$(printf %q "$CFG_APP")
LAUNCHER=$(printf %q "$CFG_UHOME/.local/bin/$CFG_LAUNCHER")
APP_PREFIX=$(printf %q "${PREFIX:-}")
SOCKET=$(printf %q "$CFG_SOCKET")
EOF
    cat >> "$APP_DIR/pd.new" <<'EOF'
starting() { if [ "$PD_L" = es ]; then echo "Iniciando $NAME..."; else echo "Starting $NAME..."; fi; }
open_ubuntu() { proot-distro login "$DISTRO" -- bash -lic "PREFIX=$(printf %q "${PREFIX:-$APP_PREFIX}") exec $LAUNCHER"; }

if [ "${1:-}" = --screen ]; then    # what runs inside the tmux session
    starting
    if ! open_ubuntu; then
        # The reason stays on screen; opening the app again starts over.
        tmux set-option @pd_ended 1
        echo
        if [ "$PD_L" = es ]; then read -r -p "Presiona Enter para cerrar "; else read -r -p "Press Enter to close "; fi
    fi
    exit 0
fi
if [ "$#" -gt 0 ]; then exec proot-distro "$@"; fi
starting
termux-wake-lock 2>/dev/null
if ! command -v tmux >/dev/null; then open_ubuntu; exit; fi

# One tmux session, "pd": it is opened again if it exists, otherwise started.
export TMUX_TMPDIR="$APP"    # the same place whether typed or tapped
unset TMUX
tm=(tmux -u -L "$SOCKET" -f "$APP/tmux.conf")
state=$("${tm[@]}" list-panes -t =pd: -F '#{pane_dead}#{@pd_ended}' 2>/dev/null)
if [ -n "$state" ] && [ "$state" != 0 ]; then "${tm[@]}" kill-session -t =pd; fi    # its chat had ended
exec "${tm[@]}" new-session -A -D -s pd "$BASH" "$APP/pd" --screen
EOF
    mv -f "$APP_DIR/pd.new" "$APP_DIR/pd"    # in one move: a pd that is running keeps reading its old copy
    cat > "$APP_DIR/tmux.conf" <<'EOF'
# The app's own tmux settings (it does not read or change yours).
set -g status off
set -g prefix None
set -g mouse off
set -g history-limit 20000
set -s escape-time 10
set -g focus-events on
set -g set-clipboard on
set -g default-terminal "xterm-256color"
set -as terminal-features ",xterm*:RGB"
# Stay on Termux's normal screen, so swiping also scrolls the login screen (in the chat, Claude scrolls itself).
set -as terminal-overrides ",xterm*:smcup@:rmcup@"
EOF
    chmod 755 "$APP_DIR/pd"
    # proot-distro installs its own "pd"; replace it now, and add a shell function so a later update can't undo it.
    rm -f "$BIN_DIR/pd"
    cp "$APP_DIR/pd" "$BIN_DIR/pd"
    chmod 755 "$BIN_DIR/pd"
    if ! grep -qF "# >>> $CFG_HOME_NAME >>>" "$RC_FILE" 2>/dev/null; then
        printf '\n# >>> %s >>>\npd() { bash "%s/pd" "$@"; }\n# <<< %s <<<\n' "$CFG_HOME_NAME" "$APP_DIR" "$CFG_HOME_NAME" >> "$RC_FILE"
    fi
}

# ---------------------------------------------------------------- the app takes over
# What the install screen reads: where the install is, and the sentence to show if it stopped.
state() {  # state <base|setup|done> [error]
    local err=${2:-}
    err=${err//\\/}; err=${err//\"/}
    printf '{"phase": "%s", "step": %d, "lang": "%s", "rootfs": "%s", "error": "%s"}\n' "$1" "$N" "$L" \
        "${PREFIX:-}/var/lib/proot-distro/containers/$DISTRO/rootfs" "$err" > "$APP_DIR/install.json.tmp" &&
        mv -f "$APP_DIR/install.json.tmp" "$APP_DIR/install.json"
}

alive() {  # alive <pid file> <word in its command>
    local p
    p=$(cat "$1" 2>/dev/null)
    [[ $p =~ ^[0-9]+$ ]] && tr '\0' ' ' 2>/dev/null < "/proc/$p/cmdline" | grep -q "$2"
}

# The engine files, and the line that wakes it when the app is opened.
step_engine() {
    mkdir -p "$APP_DIR"
    if [ "$KIT_DIR" != "$APP_DIR/kit" ]; then
        rm -rf "$APP_DIR/kit.new"; mkdir -p "$APP_DIR/kit.new"
        if [ -n "$KIT_DIR" ]; then
            tar -C "$KIT_DIR" --exclude=__pycache__ --exclude=.git --exclude=.ntfy_topic --exclude=./jobs --exclude=./work --exclude=./updates --exclude=./review/data -cf - . | tar -C "$APP_DIR/kit.new" -xf -
        else
            command -v git >/dev/null || DEBIAN_FRONTEND=noninteractive pkg install -y git
            GIT_TERMINAL_PROMPT=0 git clone --depth 1 -- "$KIT_REPO" "$APP_DIR/kit.new"
        fi
        test -f "$APP_DIR/kit.new/setup/installer.py"
        rm -rf "$APP_DIR/kit"; mv "$APP_DIR/kit.new" "$APP_DIR/kit"
    fi
    cp "$APP_DIR/kit/setup/engine.sh" "$APP_DIR/engine.sh"
    cp "$APP_DIR/kit/setup/open.sh" "$APP_DIR/open.sh"
    printf 'DISTRO=%q\nPD_PORT=%q\nPD_L=%q\nKIT=%q\nEDITOR_HOME=%q\n' "$DISTRO" "$PORT" "$L" "$APP_DIR/kit" "$CFG_HOME" > "$APP_DIR/engine.env"
    if ! grep -qF "# >>> $CFG_HOME_NAME engine $APP_DIR >>>" "$RC_FILE" 2>/dev/null; then
        printf '\n# >>> %s engine %s >>>\n(nohup bash "%s/engine.sh" "%s" >> "%s/engine.log" 2>&1 &)\n# <<< %s engine <<<\n' \
            "$CFG_HOME_NAME" "$APP_DIR" "$APP_DIR" "$APP_DIR" "$APP_DIR" "$CFG_HOME_NAME" >> "$RC_FILE"
    fi
}

step_python() {
    if command -v python3 >/dev/null || command -v python >/dev/null; then echo "python is installed"; return 0; fi
    [ "$TEST" = 1 ] && return 1
    DEBIAN_FRONTEND=noninteractive pkg install -y -o Dpkg::Options::=--force-confold python
}

open_app() {      # only once something answers on the port (up to about 20 s): never a "can't be reached" page
    if [ "$TEST" = 1 ] || ! command -v termux-open-url >/dev/null; then return 0; fi
    # Inside the Android app (it writes firstrun.sh) the app already shows this page itself: opening a browser would open Chrome.
    if [ -f "$HOME/.pocketeditor/firstrun.sh" ]; then return 0; fi
    local end=$((SECONDS + 20))
    until curl -fs -m 2 -o /dev/null "http://127.0.0.1:$PORT/api/health" 2>/dev/null; do
        if ((SECONDS >= end)); then
            say "$(t 'The app is still starting. Wait a moment, then open the address below.' 'La app sigue iniciando. Espera un momento y abre la dirección de abajo.')"
            say "http://localhost:$PORT"
            return 0
        fi
        sleep 0.5
    done
    termux-open-url "http://localhost:$PORT" || true
}

background() {
    BACKGROUND=1; PHASE=base
    if alive "$APP_DIR/background.pid" 'bootstrap.sh'; then exit 0; fi
    echo $$ > "$APP_DIR/background.pid"
    : > "$APP_DIR/bootstrap-running"
    [ "$TEST" = 1 ] || termux-wake-lock 2>/dev/null
    if ! alive "$APP_DIR/installer.pid" 'installer.py'; then
        nohup "$(command -v python3 || command -v python)" "$APP_DIR/kit/setup/installer.py" "$APP_DIR" "$PORT" >> "$APP_DIR/installer.log" 2>&1 &
        echo $! > "$APP_DIR/installer.pid"
    fi
    N=3; TOTAL=9
    run_step 1200 step_ubuntu "Installing Ubuntu" "Instalando Ubuntu" \
        "Ubuntu could not be installed." "No se pudo instalar Ubuntu."
    run_step 1200 step_tools "Installing basic tools in Ubuntu" "Instalando herramientas básicas en Ubuntu" \
        "The basic tools could not be installed in Ubuntu." "No se pudieron instalar las herramientas básicas en Ubuntu."
    claude_ahead
    run_step 600  step_kit "Putting the kit inside Ubuntu" "Poniendo el kit dentro de Ubuntu" \
        "The kit could not be copied into Ubuntu." "No se pudo copiar el kit dentro de Ubuntu."
    run_step 60   step_command "Making the pd command" "Creando el comando pd" \
        "The pd command could not be created." "No se pudo crear el comando pd."
    # The kit's own setup inside Ubuntu (ten steps, each with its own time limit; no AI). One retry on its own.
    PHASE=setup; state setup
    local run="bash $CFG_KITDL/setup/setup.sh" inapp
    inapp="PREFIX=$(printf %q "${PREFIX:-}")"       # Ubuntu does not get PREFIX by itself
    if ! proot-distro login "$DISTRO" -- bash -c "$inapp PD_LANG=$L timeout 7200 $run" >> "$LOG" 2>&1 &&
        ! proot-distro login "$DISTRO" -- bash -c "$inapp PD_LANG=$L timeout 7200 $run" >> "$LOG" 2>&1; then
        stop "$(grep -a 'ERROR:' "$LOG" | tail -n 1 | sed 's/^ERROR: //')"
    fi
    [ -z "$CLAUDE" ] || wait "$CLAUDE"          # a failed download is run again just below
    CLAUDE=
    run_step 1800 step_claude "Installing Claude Code" "Instalando Claude Code" \
        "Claude Code could not be installed." "No se pudo instalar Claude Code."
    run_step 300  step_firstrun "Preparing Claude's first start" "Preparando el primer inicio de Claude" \
        "Claude's first start could not be prepared." "No se pudo preparar el primer inicio de Claude."
    proot-distro login "$DISTRO" -- bash -c "$inapp $run --finish" >> "$LOG" 2>&1 || stop "$(t 'The setup could not be finished.' 'No se pudo terminar la instalación.')"
    : > "$APP_DIR/installed"
    rm -f "$LOG.step" "$WHY" "$APP_DIR/bootstrap-running" "$APP_DIR/background.pid"
    N=$TOTAL; state done
    sleep 4
    if alive "$APP_DIR/installer.pid" 'installer.py'; then kill "$(cat "$APP_DIR/installer.pid")" 2>/dev/null; fi
    rm -f "$APP_DIR/installer.pid"
    exec bash "$APP_DIR/engine.sh" "$APP_DIR"
}

# ---------------------------------------------------------------- run
main() {
    if [ -z "${PREFIX:-}" ] || ! command -v pkg >/dev/null; then
        say "ERROR: $(t "Run this in the $CFG_APP app, not inside Ubuntu or another system." "Ejecuta esto en la app $CFG_APP, no dentro de Ubuntu ni en otro sistema.")"
        exit 1
    fi
    mkdir -p "$APP_DIR"
    # The editor's local door is locked with a secret only this app can read (made once, kept private).
    if [ ! -s "$APP_DIR/token" ]; then
        (umask 077; head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$APP_DIR/token.new" && mv "$APP_DIR/token.new" "$APP_DIR/token")
    fi
    LOG=$APP_DIR/bootstrap.log
    WHY=$APP_DIR/.why
    [ "${1:-}" = --background ] || { : > "$LOG"; : > "$APP_DIR/steps.log"; }
    KIT_DIR=
    local here
    here=$(cd "$(dirname "${BASH_SOURCE[0]:-.}")/.." 2>/dev/null && pwd)
    [ -n "$here" ] && [ -f "$here/kit.py" ] && [ -f "$here/setup/launch.sh" ] && KIT_DIR=$here
    export DISTRO IMAGE KIT_REPO KIT_DIR TEST APP_DIR BIN_DIR RC_FILE PROPS L LOG WHY PREFIX
    export PORT ${!CFG_@}
    export -f t say why mark in_ubuntu have_distro storage_ok step_storage step_update step_proot step_ubuntu step_tools step_claude step_kit step_firstrun step_command step_engine step_python
    if [ "${1:-}" = --background ]; then background; return; fi
    if [ -f "$APP_DIR/installed" ]; then       # already installed: wake it and show it
        step_engine
        (nohup bash "$APP_DIR/engine.sh" "$APP_DIR" >> "$APP_DIR/engine.log" 2>&1 &)
        say "$(t "$CFG_APP is already installed. Opening it in your browser." "$CFG_APP ya está instalado. Abriéndolo en tu navegador.")"
        open_app; return 0
    fi

    if alive "$APP_DIR/background.pid" 'bootstrap.sh'; then      # the install is already going: just show it
        say "$(t 'The setup is already going. Opening it in your browser.' 'La instalación ya está en marcha. Abriéndola en tu navegador.')"
        open_app; return 0
    fi
    say "$(t "$CFG_APP: one moment, then the rest happens in your browser." "$CFG_APP: un momento y lo demás pasa en tu navegador.")"
    [ "$TEST" = 1 ] || termux-wake-lock 2>/dev/null
    TOTAL=5
    storage_ok || say "$(t 'Android will ask for access to your files: tap ALLOW.' 'Android te pedirá acceso a tus archivos: toca PERMITIR.')"
    run_step 150  step_storage "Access to your files" "Acceso a tus archivos" \
        "$CFG_APP could not get access to your files." "$CFG_APP no pudo obtener acceso a tus archivos."
    run_step 600  step_update "Updating the $CFG_APP package list" "Actualizando la lista de paquetes de $CFG_APP" \
        "$CFG_APP could not update its package list; type termux-change-repo, pick another server, and run this again." \
        "$CFG_APP no pudo actualizar su lista de paquetes; escribe termux-change-repo, elige otro servidor y ejecuta esto otra vez."
    run_step 900  step_proot "Installing proot-distro and tmux" "Instalando proot-distro y tmux" \
        "proot-distro or tmux could not be installed; type pkg upgrade -y and run this again." \
        "No se pudo instalar proot-distro o tmux; escribe pkg upgrade -y y ejecuta esto otra vez."
    run_step 600  step_python "Getting the app ready" "Preparando la app" \
        "Python could not be installed." "No se pudo instalar Python."
    run_step 600  step_engine "Opening the app" "Abriendo la app" \
        "The app files could not be copied." "No se pudieron copiar los archivos de la app."
    nohup "$(command -v python3 || command -v python)" "$APP_DIR/kit/setup/installer.py" "$APP_DIR" "$PORT" >> "$APP_DIR/installer.log" 2>&1 &
    echo $! > "$APP_DIR/installer.pid"
    N=3; state base
    local own=; ! command -v setsid >/dev/null || own=setsid      # its own session, so closing this screen doesn't stop it
    $own nohup bash "$APP_DIR/kit/setup/bootstrap.sh" --background >> "$APP_DIR/background.log" 2>&1 < /dev/null &
    sleep 2
    open_app
    say ""
    say "$(t "Now look at your browser: http://localhost:$PORT  You can leave $CFG_APP; don't swipe it closed." \
             "Ahora mira tu navegador: http://localhost:$PORT  Puedes salir de $CFG_APP; no lo cierres.")"
}

main "$@"
