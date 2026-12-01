# ghst

AI ghost-text autocomplete for zsh. As you type, ghst suggests the rest of the command in grey; press End to take it. It can also turn plain English into a command (Cmd+I) and suggest a fix after a command fails.

```
$ git sta‹tus --short›
```

It runs on a local model (fast, private, free) or on a cloud provider, works in any terminal, and never runs anything for you: every suggestion lands in your prompt for you to accept or ignore.

## Features

- **Ghost text as you type.** Your best matching past command shows at once, then the model's suggestion, which knows your directory, git branch, project type and recent commands.
- **Fixes from the last command's output** (opt in). After `git pussh` prints "The most similar command is push", the empty prompt offers `git push`.
- **Plain English to a command.** Press Cmd+I (or Ctrl+G), type "find python files changed this week", and get `find . -name "*.py" -mtime -7` in your prompt to review.
- **Local or cloud.** A local server (oMLX, Ollama, LM Studio), your ChatGPT Plus or Pro plan, the OpenAI API or the Anthropic API.
- **History search in plain English** (optional hotkey).

## Requirements

- zsh 5.9 or newer (the macOS default is fine)
- Python 3.10 or newer
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (or pipx)
- A model to talk to: see [Choose a model](#choose-a-model). On Apple Silicon a local model is the best choice.

Tested on macOS. Linux should work but has seen less use.

## Install

**1. Install the `ghst` command**

```bash
uv tool install git+https://github.com/billyjacoby/ghst
```

With pipx instead: `pipx install git+https://github.com/billyjacoby/ghst`.

> The `ghst` package on PyPI is the original upstream project and doesn't have the features described here, so install from this repository.

**2. Run the setup wizard**

```bash
ghst init
```

It asks three things:

1. **Add ghst to `~/.zshrc`?** Press Enter. It adds one line: `eval "$(ghst shell-init zsh)"`.
2. **Provider.** Pick one with the arrow keys (see [Choose a model](#choose-a-model)) and enter its URL or API key.
3. **Models.** Pick one for ghost text (fast matters most) and one for Cmd+I (smart matters most). Type to filter the list.

It finishes with a real test suggestion and its timing, then starts the background daemon.

**3. Reload your shell**

```bash
exec zsh
```

Start typing a command. After a short pause the suggestion appears in grey.

### Optional extras

**Map Cmd+I.** Terminals don't send Cmd+key to the shell, so tell yours to send the code ghst listens for. Ctrl+G works without this.

- Ghostty (`~/.config/ghostty/config`): `keybind = cmd+i=text:\x1b[105;9u`
- iTerm2: Settings → Profiles → Keys → Key Mappings → add Cmd+I, action "Send Escape Sequence", value `[105;9u`
- Rex (`~/.config/rex/init.lua`): `rex.bind("cmd+i", "com.superlogical.terminal.write", { data = "\27[105;9u" })`

**Suggestions from the last command's output.** Turn it on, then add one line near the top of `~/.zshrc` (above Powerlevel10k's instant prompt if you use it):

```bash
ghst set capture_output on
```

```zsh
[[ -r "${XDG_CACHE_HOME:-$HOME/.cache}/ghst/recorder.zsh" ]] && source "${XDG_CACHE_HOME:-$HOME/.cache}/ghst/recorder.zsh"
```

Open a new tab to start using it. See [Using the last command's output](#using-the-last-commands-output) for what this does.

**History search hotkey.** `ghst set history_search_hotkey '^R'` makes Ctrl+R search your history in plain English.

### Update and uninstall

```bash
uv tool upgrade ghst      # update to the latest commit
```

To remove ghst: run `ghst stop` and `uv tool uninstall ghst`, delete the `eval "$(ghst shell-init zsh)"` line (and the recorder line, if you added it) from `~/.zshrc`, and delete `~/.config/ghst`.

## Choose a model

Run `ghst provider` at any time to switch; ghst remembers each provider's keys, URLs and models, so switching back keeps them. `ghst model` changes just the models.

| Provider | Cost | Privacy | Setup |
|---|---|---|---|
| **Local server** (oMLX, Ollama, LM Studio) | Free | Nothing leaves your machine | Install the server and download models |
| **ChatGPT plan** | Uses your Plus or Pro allowance | Sent to OpenAI | `ghst login` in the browser |
| **OpenAI API** | Per token | Sent to OpenAI | API key from platform.openai.com |
| **Anthropic API** | Per token | Sent to Anthropic | API key from console.anthropic.com |

### Recommended: local models on oMLX (Apple Silicon)

This is the fastest setup we've found:

| Job | Model | Size | Speed |
|---|---|---|---|
| Ghost text | `mlx-community/Qwen2.5-Coder-1.5B-4bit` | ~0.9 GB | ~45ms |
| Cmd+I | `mlx-community/Qwen3-Coder-30B-A3B-Instruct-8bit` | ~30 GB | ~200–600ms |

1. Install [oMLX](https://github.com/jundot/omlx) and download both models from its model page.
2. In `ghst init` (or `ghst provider`), choose **Local server**, keep `http://localhost:8000/v1`, and accept the offer to reuse oMLX's API key.
3. Pick the two models above.

Use the **base** Qwen2.5-Coder model for ghost text, not `-Instruct`. ghst sees that it's a base coder model and asks it to fill in the rest of the line, which small base models do well; small chat models mostly repeat what you typed. Measured on 14 commands that weren't in history:

| Ghost-text model | Median | No suggestion |
|---|---|---|
| Qwen2.5-Coder-1.5B **base** | 44ms | 0 of 14 |
| Qwen2.5-Coder-1.5B-Instruct | ~63ms | about half |
| Qwen2.5-Coder-3B base | 66ms | 2 of 14, and less accurate |
| Qwen2.5-Coder-7B base | 167ms | 0 of 14 |
| Qwen3-Coder-30B-A3B-Instruct | 182ms | 0 of 14, the most accurate |

With less memory, use the 1.5B base model for both jobs. Ollama and LM Studio work the same way at their own URLs (Ollama's is `http://localhost:11434/v1`).

### Your ChatGPT plan

```bash
ghst login            # sign in with ChatGPT in the browser, then pick models
ghst logout           # revoke and remove the tokens
```

ghst uses OpenAI's [open-source plan usage flow](https://developers.openai.com/siwc/token-sharing-open-source). Requests count against your plan's shared allowance, which you can see or cap at [ChatGPT settings → Usage](https://chatgpt.com/settings/usage). When the allowance runs out, requests stop; ghst never switches to paid API billing. Tokens are stored in `~/.config/ghst/chatgpt.json`, readable only by you.

## Usage

### Keys

| Key | What it does |
|---|---|
| **End**, **Cmd+→**, **Ctrl+E** or **Shift+→** | Accept the whole suggestion |
| **→** | Accept the next word or path segment (`src/`, then `ghst/`, …) |
| **Tab** | zsh's own completion, as always. When there's nothing to complete, it accepts the whole suggestion |
| **Esc** | Dismiss the suggestion |
| **Cmd+I** or **Ctrl+G** | Describe a command in plain English |
| **Ctrl+Z** | Undo a generated command |
| **Ctrl+/** | Show a cheat sheet of these keys |

`ghst set tab_behavior accept` makes Tab always accept the suggestion.

### Plain English to a command (Cmd+I or Ctrl+G)

```
$ █                          # press Cmd+I
ghst> find python files modified this week
$ find . -name "*.py" -mtime -7█
```

The command goes into your prompt for review. It is **never run automatically**. Ctrl+Z puts back what you had typed before.

### Using the last command's output

```
$ git pussh
git: 'pussh' is not a git command. See 'git --help'.

The most similar command is
	push
$ ‹git push›
```

A shell can't see what its commands printed, so with `capture_output` on, ghst runs zsh under a small recorder, like `script(1)`, that sits between the terminal and zsh and keeps the tail of each command's output. Programs still talk to a real terminal, so colors, progress bars and full-screen apps work as before, in any terminal and inside tmux.

- The empty prompt gets a suggestion only when the command failed or its output points somewhere ("did you mean", "run …", "use …"). Ctrl+C doesn't count as a failure.
- Output from full-screen apps and from the commands in `proactive_capture_blocklist` (ssh, vim, less, python, …) isn't kept.
- The `.zshrc` line from [Optional extras](#optional-extras) starts the recorder before the rest of `.zshrc` runs. Without it, capture still works, but `.zshrc` runs twice on each new tab (about 150ms), and with Powerlevel10k's instant prompt on, the recorder doesn't start at all.
- `GHST_NO_CAPTURE=1` skips the recorder for one shell. `proactive_suggestions = false` keeps the output for suggestions as you type but leaves the empty prompt alone.

### History search

```
ghst history> that docker command for postgres
  → docker exec -it postgres-dev psql -U admin -d myapp
    docker run -d --name postgres-dev -e POSTGRES_PASSWORD=secret postgres:15
```

Unbound by default; set a key with `ghst set history_search_hotkey '^R'`.

## Configuration

Change settings with `ghst set <key> <value>`; `ghst help settings` lists every one with its current value. They live in `~/.config/ghst/config.toml`:

```toml
[provider]                              # easiest to set with `ghst provider`
name = "openai"                         # "openai" (OpenAI or a local server), "anthropic", "chatgpt"
api_base_url = "http://localhost:8000/v1"   # oMLX; leave out for OpenAI itself
api_key = "..."                         # or set the GHST_API_KEY environment variable
model = "Qwen3-Coder-30B-A3B-Instruct-8bit"       # Cmd+I
autocomplete_model = "Qwen2.5-Coder-1.5B-4bit"    # ghost text

[ui]
autocomplete_delay_ms = 100             # pause before asking for a suggestion
autocomplete_min_chars = 2              # characters typed before suggestions start
tab_behavior = "complete"               # or "accept"
nl_hotkey = "^G ^[[105;9u"              # Cmd+I / Ctrl+G (space-separated keys)
history_search_hotkey = ""              # "" = unbound, "^R" to take Ctrl+R
history_source = "auto"                 # past commands: "auto" (atuin, else zsh), "atuin", "zsh", "off"
capture_output = false                  # suggestions see the last command's output (new tabs)
autocomplete_mode = "auto"              # "chat", or "fim" (fill-in-the-middle) for base coder models
autocomplete_timeout_ms = 3000          # give up on a suggestion after this long
ghost_color = "#6e7681"                 # ghost text color (hex or 256-color index)
```

See [`config/default.toml`](config/default.toml) for all settings.

## Commands

| Command | Description |
|---|---|
| `ghst init` | First-time setup: shell line, provider, models, daemon |
| `ghst provider` | Pick a provider and connect; ends with a timed test suggestion |
| `ghst provider set <local\|chatgpt\|openai\|anthropic>` | Same, skipping the menu |
| `ghst model` | Pick the ghost-text and Cmd+I models (type to filter) |
| `ghst model list` / `ghst model set <name>` | List models, or set one directly |
| `ghst login` / `ghst logout` | Sign in with ChatGPT to use your plan / sign out |
| `ghst status` | Daemon, provider, server check, last error |
| `ghst set` / `get` / `reset <key>` | Change, show or reset one setting |
| `ghst help settings` | Every setting, what it does and its current value |
| `ghst start` / `ghst stop` | Start or stop the daemon (normally automatic) |
| `ghst help [command]` | Overview, or details for one command |

## Troubleshooting

- **No ghost text.** Run `ghst status`: it checks the daemon and the server, and shows the last error. Make sure you opened a new shell (or ran `exec zsh`) after `ghst init`.
- **Suggestions are slow.** The first request after picking a model can take a few seconds while the server loads it. `ghst provider` ends with a timed test suggestion; a smaller ghost-text model helps most.
- **Cmd+I does nothing.** Your terminal isn't sending it; see [Optional extras](#optional-extras), or use Ctrl+G.

## How it works

```
zsh (ZLE widgets)  ←── Unix socket ──→  ghst daemon (Python, asyncio)
  autocomplete.zsh                         daemon.py → llm.py → your model
  nl-command.zsh                           context.py, safety.py
```

The zsh side sends each request over a Unix socket to a background daemon, which gathers context and asks the model. The daemon starts by itself on first use.

Each suggestion request includes:

| Context | Example | What it helps with |
|---|---|---|
| Directory listing | `src/  tests/  README.md` | Real file and folder names |
| Git branch and status | `on main (dirty)` | `git commit`, `git push`, `git stash` |
| Git branches | `feature/auth, develop` | `git checkout`, `git merge` |
| Project type | `python, docker` | `uv run pytest` rather than `npm test` |
| Active environment | `venv:.venv` | Which `python` you get |
| Recent commands and exit status | last 5 | Your patterns, and whether the last command failed |
| Last command's output | with `capture_output` on | Fixes after a failure |

Context is gathered locally and cached for 5 seconds so fast typing doesn't redo the work.

## Privacy

With a local server, nothing leaves your machine. With a cloud provider, ghst sends:

- what you've typed so far
- the current directory and its (non-hidden) file names
- recent commands (the last 5–10)
- git branch, dirty status and local branch names
- project type and active environment name (virtualenv, conda env, `NODE_ENV`)
- the last 20–50 lines of the last command's output, only with `capture_output` on and only when the command failed or its output hints at a next command

It does **not** send file contents (unless they were printed in the terminal), hidden files, environment variables, or SSH keys. API keys, passwords and tokens are stripped from history and output before anything is sent.

## Development

```bash
git clone https://github.com/billyjacoby/ghst.git
cd ghst
uv sync --extra dev
uv run ghst init           # points ~/.zshrc at this checkout
exec zsh
```

```bash
uv run pytest                    # tests
uv run ruff check .              # lint
uv run basedpyright              # type check
```

The daemon restarts itself when you edit its Python files (the shell checks every 30 commands), so there's no need to run `ghst stop` and `ghst start` by hand.

## Credits

A fork of [insprd/ghst](https://github.com/insprd/ghst). MIT licensed.
