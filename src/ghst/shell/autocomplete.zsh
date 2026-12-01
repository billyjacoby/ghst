# autocomplete.zsh — ZLE ghost text widget
# Inline suggestions drawn by zle itself: POSTDISPLAY, dimmed with region_highlight

# ── State ────────────────────────────────────────────────────────────────────
typeset -g __GHST_SUGGESTION=""
typeset -g __GHST_TIMER_FD=""
typeset -g __GHST_LAST_BUFFER=""
typeset -g __GHST_PENDING_BUFFER=""
typeset -g __GHST_REQ_BUFFER=""
typeset -gi __GHST_PENDING_CURSOR=0
typeset -gi __GHST_GHOST_VISIBLE=0
typeset -gi __GHST_FROM_HISTORY=0  # the shown suggestion is a history match
typeset -g __GHST_RESPONSE_FD=""
typeset -gi __GHST_AUTOCOMPLETE_DISABLED=0

# ── Configuration ────────────────────────────────────────────────────────────
typeset -gi __GHST_DELAY=${__GHST_DELAY:-100}
typeset -gi __GHST_DELAY_SHORT=${__GHST_DELAY_SHORT:-50}
typeset -gi __GHST_DELAY_THRESHOLD=${__GHST_DELAY_THRESHOLD:-8}
typeset -gi __GHST_MIN_CHARS=${__GHST_MIN_CHARS:-2}
typeset -g  __GHST_GHOST_HL=${__GHST_GHOST_HL:-fg=243}

# ── Ghost text ───────────────────────────────────────────────────────────────
# The suggestion is POSTDISPLAY (text zle shows after the buffer but doesn't
# edit), so zle wraps, scrolls and erases it like the rest of the line.
# Highlight offsets count from the start of BUFFER, so the ghost text starts
# at ${#BUFFER}: redraw after any change to the buffer. Callers run zle -R
# after drawing when they aren't about to return to zle.
__ghst_erase_ghost() {
    if (( __GHST_GHOST_VISIBLE )); then
        POSTDISPLAY=""
        region_highlight=("${(@)region_highlight:#*memo=ghst}")
        __GHST_GHOST_VISIBLE=0
    fi
}

__ghst_draw_ghost() {
    if [[ -n "$__GHST_SUGGESTION" ]]; then
        POSTDISPLAY="$__GHST_SUGGESTION"
        region_highlight=("${(@)region_highlight:#*memo=ghst}"
            "${#BUFFER} $(( ${#BUFFER} + ${#POSTDISPLAY} )) $__GHST_GHOST_HL memo=ghst")
        __GHST_GHOST_VISIBLE=1
    fi
}

# ── Clear suggestion state + erase from screen ──────────────────────────────
__ghst_clear_suggestion() {
    __ghst_erase_ghost
    __GHST_SUGGESTION=""
    __GHST_LAST_BUFFER=""
}

# ── JSON-escape $1 into REPLY ────────────────────────────────────────────────
__ghst_json_str() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\n'/\\n}"
    s="${s//$'\t'/\\t}"
    s="${s//[[:cntrl:]]/}"
    REPLY="\"$s\""
}

# ── Send async request to daemon ─────────────────────────────────────────────
__ghst_send_request() {
    local buffer="$1" cursor_pos="$2"

    [[ -S "$__GHST_SOCKET" ]] || { __ghst_restart_daemon; return 1; }

    # Build the JSON request in pure zsh (no subprocess per request)
    local -a hist parts
    local h REPLY
    hist=("${(@f)$(fc -ln -5 -1 2>/dev/null)}")
    for h in "${hist[@]}"; do
        [[ -n "$h" ]] || continue
        __ghst_json_str "$h"; parts+=("$REPLY")
    done
    # zsh history source: prefix matches from this shell's history, newest first
    local -a matches match_parts
    if [[ "$__GHST_HISTORY_SOURCE" == zsh && -n "$buffer" ]] && (( ${__GHST_HISTORY_LIMIT:-5} > 0 )); then
        zmodload -F zsh/parameter p:history 2>/dev/null
        # (b) + ~ match the typed text literally, even with GLOB_SUBST set
        matches=( "${(@M)${(@v)history}:#${~${(b)buffer}}?*}" )
        matches=( "${(@u)matches:#*$'\n'*}" )
        for h in "${(@)matches[1,${__GHST_HISTORY_LIMIT:-5}]}"; do
            __ghst_json_str "$h"; match_parts+=("$REPLY")
        done
    fi
    local match_field=""
    [[ "$__GHST_HISTORY_SOURCE" == zsh ]] && match_field=",\"history_matches\":[${(j:,:)match_parts}]"

    # What the last command printed, when the shell runs under ghst's
    # recorder: the daemon reads it from the recorder's file
    local output_field=""
    if [[ -n "$GHST_PTY_OUT" ]] && (( __GHST_PTY_SEQ )); then
        __ghst_json_str "$GHST_PTY_OUT"; local out_json="$REPLY"
        __ghst_json_str "$__GHST_LAST_CMD"
        output_field=",\"last_command\":$REPLY,\"output_file\":$out_json,\"output_seq\":$__GHST_PTY_SEQ"
    fi

    __ghst_json_str "$buffer"; local buf_json="$REPLY"
    __ghst_json_str "$PWD"; local cwd_json="$REPLY"
    local json_req="{\"type\":\"complete\",\"request_id\":\"ac-$RANDOM\",\"buffer\":$buf_json,\"cursor_pos\":$cursor_pos,\"cwd\":$cwd_json,\"shell\":\"zsh\",\"history\":[${(j:,:)parts}],\"exit_status\":${__GHST_LAST_EXIT:-0},\"stream_history\":true$match_field$output_field}"
    __GHST_REQ_BUFFER="$buffer"
    __GHST_FROM_HISTORY=0

    # Close any previous in-flight request
    if [[ -n "$__GHST_RESPONSE_FD" ]]; then
        zle -F $__GHST_RESPONSE_FD 2>/dev/null
        { exec {__GHST_RESPONSE_FD}<&- } 2>/dev/null
        __GHST_RESPONSE_FD=""
    fi

    # Connect via zsh native socket
    zmodload zsh/net/socket 2>/dev/null || return 1
    if ! zsocket "$__GHST_SOCKET" 2>/dev/null; then
        __ghst_restart_daemon  # socket file left by a daemon that died
        return 1
    fi
    __GHST_RESPONSE_FD=$REPLY

    print -r -u $__GHST_RESPONSE_FD -- "$json_req"

    # Watch for response (as a widget, so BUFFER is readable in the handler)
    zle -F -w $__GHST_RESPONSE_FD __ghst_on_response
}

# ── Handle async response ────────────────────────────────────────────────────
__ghst_on_response() {
    local fd="$1"

    local response=""
    if ! read -r -u $fd response 2>/dev/null; then
        zle -F $fd
        { exec {fd}<&- } 2>/dev/null
        __GHST_RESPONSE_FD=""
        return
    fi

    # A "partial" line is the instant history match; the model's answer follows
    local partial=0
    if [[ "$response" == *'"partial": true'* ]]; then
        partial=1
    else
        zle -F $fd
        { exec {fd}<&- } 2>/dev/null
        __GHST_RESPONSE_FD=""
    fi

    # Extract suggestion (pure shell). It is always the last field.
    local suggestion=""
    if [[ "$response" == *'"suggestion": "'* ]]; then
        suggestion="${response#*\"suggestion\": \"}"
        suggestion="${suggestion%\"\}}"
        suggestion="${suggestion//\\\\/$'\x01'}"
        suggestion="${suggestion//\\\"/\"}"
        suggestion="${suggestion//\\n/$'\n'}"
        suggestion="${suggestion//\\t/$'\t'}"
        suggestion="${suggestion//$'\x01'/\\}"
    fi

    [[ -z "$suggestion" ]] && return
    (( ${#suggestion} > 200 )) && return

    # Filter out LLM artifacts (markdown, prose, multiline)
    [[ "$suggestion" == *'```'* ]] && return
    [[ "$suggestion" == *$'\n'* ]] && return
    [[ "$suggestion" == *"don't"* ]] && return
    [[ "$suggestion" == *"cannot"* ]] && return
    [[ "$suggestion" == *"I "* ]] && return
    [[ "$suggestion" == *"Sorry"* ]] && return

    # The user may have typed on since the request was sent: keep only the
    # part of the answer that still continues what is on the line now.
    (( CURSOR == ${#BUFFER} )) || return
    [[ "${BUFFER:0:${#__GHST_REQ_BUFFER}}" == "$__GHST_REQ_BUFFER" ]] || return
    local extra="${BUFFER:${#__GHST_REQ_BUFFER}}"
    [[ "${suggestion:0:${#extra}}" == "$extra" ]] || return
    suggestion="${suggestion:${#extra}}"
    [[ -z "$suggestion" ]] && return
    if [[ "$suggestion" == "$__GHST_SUGGESTION" ]]; then
        # Already on screen (e.g. kept while typing through it); still note
        # that it is a history match, so the model's answer can't replace it
        (( partial )) && __GHST_FROM_HISTORY=1
        return
    fi
    # A command from your history beats a guess: the model may only extend it
    if (( __GHST_FROM_HISTORY && ! partial )) && [[ -n "$__GHST_SUGGESTION" ]]; then
        [[ "$suggestion" == "$__GHST_SUGGESTION"* ]] || return
    fi

    __ghst_erase_ghost
    __GHST_FROM_HISTORY=$partial
    __GHST_SUGGESTION="$suggestion"
    __GHST_LAST_BUFFER="$BUFFER"
    __ghst_draw_ghost
    zle -R
}

# ── Debounce ─────────────────────────────────────────────────────────────────
__ghst_schedule_complete() {
    __ghst_cancel_debounce

    # Skip autocomplete when in NL/history mode
    (( __GHST_AUTOCOMPLETE_DISABLED )) && return

    local buffer="$BUFFER"
    local cursor_pos="$CURSOR"

    (( ${#buffer} < __GHST_MIN_CHARS )) && return

    # Prefix reuse
    if [[ -n "$__GHST_SUGGESTION" && -n "$__GHST_LAST_BUFFER" ]]; then
        if [[ "$buffer" == "${__GHST_LAST_BUFFER}"* ]]; then
            local typed_extra="${buffer#${__GHST_LAST_BUFFER}}"
            if [[ "$__GHST_SUGGESTION" == "${typed_extra}"* ]]; then
                __GHST_SUGGESTION="${__GHST_SUGGESTION#${typed_extra}}"
                __GHST_LAST_BUFFER="$buffer"
                __ghst_draw_ghost
                return
            fi
        fi
    fi

    __GHST_SUGGESTION=""
    __GHST_LAST_BUFFER=""

    # Adaptive debounce
    local delay_ms=$__GHST_DELAY
    (( ${#buffer} >= __GHST_DELAY_THRESHOLD )) && delay_ms=$__GHST_DELAY_SHORT
    local delay_s
    delay_s=$(printf '0.%03d' "$delay_ms")

    __GHST_PENDING_BUFFER="$buffer"
    __GHST_PENDING_CURSOR=$cursor_pos

    exec {__GHST_TIMER_FD}< <(sleep "$delay_s" && echo fire)
    zle -F $__GHST_TIMER_FD __ghst_debounce_fired
}

__ghst_debounce_fired() {
    local fd="$1" dummy
    read -r dummy <&$fd 2>/dev/null
    zle -F $fd
    exec {fd}<&-
    __GHST_TIMER_FD=""
    __ghst_send_request "$__GHST_PENDING_BUFFER" "$__GHST_PENDING_CURSOR"
}

__ghst_cancel_debounce() {
    if [[ -n "$__GHST_TIMER_FD" ]]; then
        zle -F $__GHST_TIMER_FD 2>/dev/null
        { exec {__GHST_TIMER_FD}<&- } 2>/dev/null
        __GHST_TIMER_FD=""
    fi
}

# ── Accept full suggestion ───────────────────────────────────────────────────
__ghst_accept_suggestion() {
    if [[ -n "$__GHST_SUGGESTION" ]]; then
        __ghst_erase_ghost
        BUFFER="${BUFFER}${__GHST_SUGGESTION}"
        CURSOR=${#BUFFER}
        __GHST_SUGGESTION=""
        __GHST_LAST_BUFFER=""
    else
        zle forward-char
    fi
}

# ── Dismiss suggestion (Esc) ─────────────────────────────────────────────────
__ghst_dismiss() {
    if [[ -n "$__GHST_SUGGESTION" ]]; then
        __ghst_clear_suggestion
        __ghst_cancel_debounce
    fi
    # In vi mode Esc must still leave insert mode
    [[ "$KEYMAP" == (main|viins) && "$(bindkey -lL main)" == *viins* ]] && zle vi-cmd-mode
}

# ── Accept one word or path segment (→) ─────────────────────────────────────
__ghst_accept_word() {
    setopt localoptions extendedglob
    if [[ -n "$__GHST_SUGGESTION" ]]; then
        __ghst_erase_ghost
        __ghst_cancel_debounce
        if [[ -n "$__GHST_RESPONSE_FD" ]]; then
            zle -F $__GHST_RESPONSE_FD 2>/dev/null
            { exec {__GHST_RESPONSE_FD}<&- } 2>/dev/null
            __GHST_RESPONSE_FD=""
        fi
        # The next piece: leading spaces, then up to and including the next
        # "/" or the spaces after the word ("src/" then "ghst/" then "shell")
        local piece="${(M)__GHST_SUGGESTION##[[:space:]]#[^[:space:]/]#(/|[[:space:]]##|)}"
        if [[ -z "$piece" || "$piece" == "$__GHST_SUGGESTION" ]]; then
            __ghst_accept_suggestion
            return
        fi
        BUFFER="${BUFFER}${piece}"
        CURSOR=${#BUFFER}
        __GHST_SUGGESTION="${__GHST_SUGGESTION:${#piece}}"
        __GHST_LAST_BUFFER="$BUFFER"
        __ghst_draw_ghost
    else
        zle forward-char
    fi
}

# ── Tab: zsh completion, or accept with tab_behavior = "accept" ──────────────
# Completion runs first; when it finds nothing for the word, Tab takes the
# whole suggestion instead (zsh reports the match count to comppostfuncs)
__ghst_note_matches() {
    __GHST_TAB_MATCHES=${compstate[nmatches]:-0}
    (( __GHST_TAB_MATCHES )) || compstate[list]=''  # no "no matches" message
}

__ghst_tab_accept() {
    if (( __GHST_TAB_ACCEPT )) && [[ -n "$__GHST_SUGGESTION" ]]; then
        __ghst_accept_suggestion
        return
    fi
    local suggestion="$__GHST_SUGGESTION" before="$BUFFER"
    # Take the ghost text off the screen (and drop a reply still on its way)
    # so it can't draw over the completion menu
    __ghst_clear_suggestion
    __ghst_cancel_debounce
    if [[ -n "$__GHST_RESPONSE_FD" ]]; then
        zle -F $__GHST_RESPONSE_FD 2>/dev/null
        { exec {__GHST_RESPONSE_FD}<&- } 2>/dev/null
        __GHST_RESPONSE_FD=""
    fi
    if [[ -z "$suggestion" ]]; then
        zle "${__GHST_TAB_WIDGET:-expand-or-complete}"
        return
    fi
    setopt localoptions nobeep
    typeset -gi __GHST_TAB_MATCHES=-1  # stays -1 if completion never ran
    typeset -ga comppostfuncs
    comppostfuncs+=(__ghst_note_matches)
    zle "${__GHST_TAB_WIDGET:-expand-or-complete}"
    comppostfuncs=("${(@)comppostfuncs:#__ghst_note_matches}")
    if (( __GHST_TAB_MATCHES == 0 )) && [[ "$BUFFER" == "$before" ]]; then
        __GHST_SUGGESTION="$suggestion"
        __ghst_accept_suggestion
    fi
}

# ── End of line: take the whole suggestion (Cmd+→, End, Ctrl+E) ──────────────
__ghst_accept_or_end() {
    if [[ -n "$__GHST_SUGGESTION" ]] && (( CURSOR == ${#BUFFER} )); then
        __ghst_accept_suggestion
    else
        zle .end-of-line
    fi
}

# ── Self-insert ──────────────────────────────────────────────────────────────
__ghst_self_insert() {
    # Typing the suggested text keeps the rest of the suggestion on screen
    if [[ -n "$__GHST_SUGGESTION" && "$KEYS" == "${__GHST_SUGGESTION[1]}" ]] \
        && (( CURSOR == ${#BUFFER} )); then
        zle .self-insert
        __GHST_SUGGESTION="${__GHST_SUGGESTION:1}"
        __GHST_LAST_BUFFER="$BUFFER"
        if [[ -n "$__GHST_SUGGESTION" ]]; then
            __ghst_draw_ghost
        else
            __ghst_erase_ghost
            __ghst_schedule_complete
        fi
        return
    fi
    __ghst_clear_suggestion
    zle .self-insert
    __ghst_schedule_complete
}

# ── Backspace ────────────────────────────────────────────────────────────────
__ghst_backward_delete() {
    __ghst_clear_suggestion
    zle .backward-delete-char
    if (( ${#BUFFER} >= __GHST_MIN_CHARS )); then
        __ghst_schedule_complete
    fi
}

# ── Enter: clean up before execution ─────────────────────────────────────────
__ghst_line_finish() {
    __ghst_clear_suggestion
    __ghst_cancel_debounce
    if [[ -n "$__GHST_RESPONSE_FD" ]]; then
        zle -F $__GHST_RESPONSE_FD 2>/dev/null
        { exec {__GHST_RESPONSE_FD}<&- } 2>/dev/null
        __GHST_RESPONSE_FD=""
    fi
    zle .accept-line
}

# ── New prompt: suggest a next command from the last one's output ──────────
# e.g. after "git pussh" fails with "The most similar command is push", ghost
# text offers "git push" on the empty line. Needs the output recorder; the
# daemon only answers when the output hints at something (or it failed).
typeset -gi __GHST_PROACTIVE_SEQ=0
__ghst_line_init() {
    (( __GHST_PROACTIVE && ! __GHST_AUTOCOMPLETE_DISABLED )) || return
    [[ -n "$GHST_PTY_OUT" && -z "$BUFFER" ]] || return
    (( __GHST_PTY_SEQ > __GHST_PROACTIVE_SEQ )) || return  # once per command
    __GHST_PROACTIVE_SEQ=$__GHST_PTY_SEQ
    __ghst_send_request "" 0
}

# ── Ctrl+C: don't leave the ghost text in the scrollback ─────────────────────
# Ctrl+C at the prompt is a signal, not a key zle passes to a widget, so this
# takes a TRAPINT (unless the user has their own) and passes the signal on
if (( ! ${+functions[TRAPINT]} )); then
    TRAPINT() {
        zle && (( __GHST_GHOST_VISIBLE )) && zle __ghst_interrupt
        return $(( 128 + $1 ))
    }
fi
__ghst_interrupt() {
    __ghst_clear_suggestion
    zle -R
}

# ── Register widgets ─────────────────────────────────────────────────────────
zle -N __ghst_self_insert
zle -N __ghst_backward_delete
zle -N __ghst_accept_suggestion
zle -N __ghst_accept_word
zle -N __ghst_tab_accept
zle -N __ghst_accept_or_end
zle -N __ghst_line_finish
zle -N __ghst_dismiss
zle -N __ghst_interrupt
zle -N __ghst_on_response
autoload -Uz add-zle-hook-widget
add-zle-hook-widget line-init __ghst_line_init

# ── Keybindings ──────────────────────────────────────────────────────────────
bindkey -M main -R ' '-'~' __ghst_self_insert   # All printable chars
bindkey '^?' __ghst_backward_delete              # Backspace
bindkey '^[[C' __ghst_accept_word                # Right arrow — accept one word or path segment
bindkey '^[OC' __ghst_accept_word                # Right arrow (application mode)
bindkey '^[[1;2C' __ghst_accept_suggestion       # Shift+Right — accept full
# Tab runs whatever Tab did before ghst loaded (fzf-tab, menu-select, ...)
if [[ -z "$__GHST_TAB_WIDGET" ]]; then
    __GHST_TAB_WIDGET="${$(bindkey '^I')##* }"
    [[ "$__GHST_TAB_WIDGET" == (__ghst_*|undefined-key|) ]] && __GHST_TAB_WIDGET=expand-or-complete
fi
bindkey '\t' __ghst_tab_accept                   # Tab
for __ghst_key in '^E' '^[[F' '^[OF' '^[[4~' '^[[8~' '^[[1;9C'; do  # Ctrl+E, End, Cmd+→
    bindkey "$__ghst_key" __ghst_accept_or_end
done
unset __ghst_key
bindkey '^M' __ghst_line_finish                  # Enter
bindkey '\e' __ghst_dismiss                      # Esc — dismiss suggestion
