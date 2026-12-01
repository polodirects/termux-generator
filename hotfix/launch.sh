#!/usr/bin/env bash
# What "pd" runs inside Ubuntu (installed as ~/.local/bin/{{LAUNCHER}}): opens Claude in the editor folder.
# The last conversation comes back (claude --continue); a brand new chat starts with Claude's greeting.
# Until the first-time setup is done, Claude starts with the setup instructions.
# This file is a template: it is installed with "config.py fill". Only one {{APP}} chat runs at a time. With words after it, they go to Claude as they are.
# PD_DRY=1 prints the command instead of running it.
export PATH="$HOME/.local/bin:$PATH"
H={{HOME}}
K={{KITDL}}
L=${PD_LANG:-$(cat "$HOME/.pd-lang" 2>/dev/null)}
mkdir -p "$H" && cd "$H" || exit 1

# Follow the phone's time zone every time (travel, another country). This never stops pd from opening.
tz=$H/setup/timezone.sh
[ -f "$tz" ] || tz=$K/setup/timezone.sh
[ "${PD_DRY:-0}" = 1 ] || timeout 10 bash "$tz" </dev/null >/dev/null 2>&1

# Not logged in yet: explain it plainly in the user's language, then start Claude's own login.
# (The answers the installer fills in also hide the login screen Claude would show, so it is started here.)
# The program way (config.json "ai.terminal_chat" off, the default): no chat in this screen once setup is done. The app
# runs the AI by itself for each request, and has its own sign-in button.
program=0
if [ "${PD_DRY:-0}" != 1 ] && [ "$#" = 0 ] && [ -f "$H/.setup-done" ] && [ -f "$H/review/runner.py" ]; then
    (cd "$H" && timeout 30 python3 -B review/runner.py mode </dev/null 2>/dev/null) | grep -qx program && program=1
fi

if [ "${PD_DRY:-0}" != 1 ] && [ -t 0 ] && [ "$program" = 0 ]; then
    logged_in() {   # exit 0 yes, 1 no. --foreground: without it the check freezes in a real terminal.
        timeout --foreground 60 claude auth status </dev/null >/dev/null 2>&1
    }
    logged_in
    if [ $? = 1 ]; then
        printf '\033[2J\033[H'
        if [ "$L" = es ]; then
            cat <<'EOF'
AHORA: ENTRA A TU CUENTA DE CLAUDE

Necesitas un plan de pago de Claude
(Pro, unos 20 dólares al mes).
El plan gratis no funciona.

1. Presiona Enter. Se abre una página
   en tu navegador. (Si no, toca el
   enlace.)
2. Toca "Continuar con Google"
   (Continue with Google). Es lo más
   fácil.
3. Verás una lista de permisos. Es
   normal, toca Autorizar (Authorize).
4. Luego desliza hacia arriba y toca
   la app {{APP}} para volver.

EOF
            read -r -p "Presiona Enter para empezar " || exit 1
        else
            cat <<'EOF'
NEXT: LOG IN TO CLAUDE

You need a paid Claude plan (Pro, about
$20 a month). The free plan won't work.

1. Press Enter. A sign-in page opens
   in your browser. (If not, tap the
   link.)
2. Tap Continue with Google (easiest).
3. You'll see a list of permissions.
   That's normal, tap Authorize.
4. Then swipe up and tap the
   {{APP}} app to come back.

EOF
            read -r -p "Press Enter to start " || exit 1
        fi
        # Without a named opener, Claude Code in Ubuntu opens no browser: use Termux's.
        opener=${PD_BROWSER:-${PREFIX:-{{TERMUX}}/usr}/bin/termux-open-url}
        if [ -z "${BROWSER:-}" ] && [ -x "$opener" ]; then
            BROWSER=$opener claude auth login --claudeai
        else
            claude auth login --claudeai
        fi
        if ! logged_in; then
            echo
            if [ "$L" = es ]; then
                echo "No se completó el inicio de sesión; escribe pd para intentarlo otra vez."
            else
                echo "The login did not finish; type pd to try again."
            fi
            exit 1
        fi
    fi
fi

# Only one chat at a time: one left over from before is closed first, and this one brings its conversation back.
PIDFILE=$HOME/.pd-claude.pid
ours() { tr '\0' ' ' 2>/dev/null < "/proc/$1/cmdline" | grep -qE 'setup/permissions\.json|bin/{{LAUNCHER}}'; }
one_chat() {
    local old i
    exec 8>"$PIDFILE.lock"
    flock -w 20 8
    old=$(cat "$PIDFILE" 2>/dev/null)
    if [[ $old =~ ^[0-9]+$ ]] && [ "$old" != $$ ] && ours "$old"; then
        kill "$old" 2>/dev/null
        for ((i = 0; i < 50; i++)); do ours "$old" || break; sleep 0.1; done
        ! ours "$old" || kill -9 "$old" 2>/dev/null
    fi
    echo $$ > "$PIDFILE"   # exec keeps this number, so it becomes Claude's
    exec 8>&-
}
case "$program ${PD_DRY:-0} ${1:-}" in "1 "* | "0 1 "* | *" --version" | *" --help") ;; *) one_chat ;; esac   # asking for the version opens no chat

# Is there a conversation to bring back? (claude --continue stops with an error when there is none.)
has_chat() {
    local dir
    dir=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects/$(pwd -P | sed 's/[^A-Za-z0-9]/-/g')
    grep -qs '"type":"assistant"' "$dir"/*.jsonl
}

# an update that was cut off is undone first
if [ "${PD_DRY:-0}" != 1 ] && [ -f "$H/updates/journal.json" ]; then timeout 900 python3 "$H/updates/runner.py" recover >> "$H/updates/update.log" 2>&1; fi
[ "${PD_DRY:-0}" = 1 ] || [ ! -f "$H/migrate.py" ] || timeout 120 python3 "$H/migrate.py" >/dev/null 2>&1

if [ -f "$H/.setup-done" ]; then
    cmd=(claude --settings "$H/setup/permissions.json")
    mdl=$(cat "$H/.claude-model" 2>/dev/null); case "$mdl" in claude-*|opusplan) cmd+=(--model "$mdl");; esac
    eff=$(cat "$H/.claude-effort" 2>/dev/null); case "$eff" in low|medium|high|xhigh|max) cmd+=(--effort "$eff");; esac
    resume_note=
    if [ "${PD_DRY:-0}" != 1 ]; then
        bash "$H/review/start_panel.sh" >/dev/null 2>&1
        [ ! -f "$H/logs/setup-ok" ] || (nice -n 15 bash "$H/setup/setup.sh" --extras >> "$H/logs/extras.log" 2>&1 &)
        # A video job that Android cut off: restart it now (finished render chunks are kept) and tell Claude about it.
        vpy=${PD_VENV:-{{VENV}}}/bin/python
        if [ -f "$H/jobs.py" ] && [ -x "$vpy" ]; then
            timeout --foreground 60 "$vpy" -I "$H/jobs.py" resume --launch --lang "${L:-en}" </dev/null
            note=$H/jobs/resume-prompt.txt
            if [ -s "$note" ]; then
                resume_note=$(cat "$note")
                rm -f "$note"
            fi
        fi
    fi
    # A message left on the app's help screen: Claude reads it as this chat starts.
    if [ -s "$H/HELP_INBOX.md" ]; then
        help_note="The user left a message on the app's help screen. Read $H/HELP_INBOX.md: it is their description of a problem. Help them with it in their language, asking first before deleting or sending anything. When it is dealt with, run: {{VPY}} -I note.py help-done"
        resume_note=${resume_note:+"$resume_note "}$help_note
    fi
    if [ "$program" = 1 ]; then
        [ -z "$resume_note" ] || (cd "$H" && printf '%s' "$resume_note" | timeout 60 python3 -B review/runner.py send)
        if [ "$L" = es ]; then echo "{{APP}} está funcionando. Puedes salir de esta pantalla."
        else echo "{{APP}} is running. You can leave this screen."; fi
        while true; do      # keeps Ubuntu (and the app's panel) alive; starts the panel again if it stopped
            sleep 30
            bash "$H/review/start_panel.sh" >/dev/null 2>&1
        done
    fi
    if [ "$#" -gt 0 ]; then
        cmd+=("$@")
    elif has_chat; then
        cmd+=(--continue ${resume_note:+"$resume_note"})
    elif [ -n "$resume_note" ]; then
        cmd+=("$resume_note")
    else
        # A new chat: Claude greets first. It needs a first message, so a short hello is sent for the user.
        if [ "$L" = es ]; then
            hello=Hola greeting="¡Hola! Pon un video en {{MEDIA_NAME}}/inbox y dime."
        else
            hello=Hi greeting="Hi! Put a video in {{MEDIA_NAME}}/inbox and tell me."
        fi
        cmd+=(--append-system-prompt "{{APP}} just opened a new chat. Its first message, \"$hello\", was sent automatically; the user did not type it. Answer that first message with exactly this sentence, nothing before or after it, and without using any tool: \"$greeting\" Do the every-chat reading and checks when the user sends their next message." "$hello")
    fi
else
    S=$K
    [ -f "$S/setup/SETUP_PROMPT.md" ] || S=$H
    # The install is a plain script with its own progress on this screen; the AI starts when it is done.
    if [ "${PD_DRY:-0}" != 1 ] && [ ! -f "$H/logs/setup-ok" ]; then
        if ! PD_LANG=${L:-en} bash "$S/setup/setup.sh"; then exit 1; fi
    fi
    if [ "$L" = es ]; then
        ask="Lee $S/setup/SETUP_PROMPT.md y sigue los pasos. Háblame en español."
    else
        ask="Read $S/setup/SETUP_PROMPT.md and follow it. Talk to me in English."
    fi
    cmd=(claude --settings "$S/setup/permissions.json")
    mdl=$(cat "$H/.claude-model" 2>/dev/null); case "$mdl" in claude-*|opusplan) cmd+=(--model "$mdl");; esac
    eff=$(cat "$H/.claude-effort" 2>/dev/null); case "$eff" in low|medium|high|xhigh|max) cmd+=(--effort "$eff");; esac
    ! has_chat || cmd+=(--continue)
    cmd+=("$ask")
fi

if [ "${PD_DRY:-0}" = 1 ]; then
    printf '%q ' "${cmd[@]}"
    echo
    exit 0
fi
exec "${cmd[@]}"
