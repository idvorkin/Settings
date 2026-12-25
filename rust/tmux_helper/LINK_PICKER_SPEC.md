# rmux_helper pick-links Specification

## Invocation

- `rmux_helper pick-links` — launches the TUI picker popup. Bound to `prefix+shift+l` in `config/herdr/config.toml`.
- `rmux_helper pick-links --json` — emits detected items as JSON to stdout and exits (no enrichment, no TUI). Useful for scripts and tests.
- `rmux_helper pick-links --enrich-deadline-ms N` — overrides the default 3-second enrichment deadline. `0` disables gh enrichment entirely.

## Categories (fixed display order)

1. Commands — commands an agent asked the human to run (see [Command detection](#command-detection))
2. Pull Requests — `github.com/OWNER/REPO/pull/N`
3. Issues — `github.com/OWNER/REPO/issues/N`
4. Commits — `github.com/OWNER/REPO/commit/SHA`
5. Files — `github.com/OWNER/REPO/(blob|tree)/REF/PATH`
6. Repos — `github.com/OWNER/REPO` (bare)
7. Gists — `gist.github.com/OWNER/ID`
8. Blog — host ∈ `BLOG_HOSTS` (v1: `idvorkin.github.io`)
9. Other links — any `https?://` not matched above
10. Servers — `ssh` context + Tailscale (`c-NNNN`, `*.ts.net`)
11. IPs — IPv4 with version-string suppression

## Command detection

Heuristics only, no model call. Tuned to how Claude Code draws into a pane: inline-code backticks are stripped, fenced code blocks lose their fences, and the agent's own tool calls render as `⎿  $ cmd`. A command is detected when:

1. A line starts with `! cmd` or `$ cmd`, after skipping gutter glyphs (`⏺ ❯ ▎ │ >`), list markers (`- `, `* `, `• `, `1. `) and backticks wrapping the whole line. The prompt echo of a human's own `! cmd` counts too.
2. `` `! cmd` `` appears anywhere in a line (agents that keep backticks).
3. It is one of the lines right after a cue line: a line ending in `:` that contains `run`, `paste`, `type`, `execute` or `enter` ("Run this:", "type this in the prompt:"). One blank line may sit between the cue and the block. The block ends at a blank line or the first line that is not a command, and is capped at 8 lines.

Lines starting with `⎿` (tool calls and their output) never yield commands. Every candidate must look like a command: its first word, past `VAR=x` assignments and `sudo`, starts with `/`, `.` or `~`, is a shell builtin (`cd`, `export`, `source`, …), or names a file on `PATH`. That check is what keeps prose after a cue line out.

Hard-wrapped commands are joined back: up to 3 following lines indented deeper than the command's line, and any line after a trailing `\` (up to 8 lines in all), are appended with one space. A join stops at a blank line or a line starting with Claude Code's `⎿`, `⏺` or `❯`.

Row columns: key = the marker (`!`, `$`, or `run` for a cue block), repo-or-host = `—`, title = the command itself (the whole command is the payload, so it is not stripped from its context line the way URLs are). The copied text is the command without its `!`/`$` marker.

## Dedup

Row key = `(category, canonical)`. Duplicates collapse into one row with a `×N` count.

## Ordering

Categories: fixed order above. Within a category: most-recent line first (closest to bottom).

## Columns

| Col           | Color                        | Content                                                     |
| ------------- | ---------------------------- | ----------------------------------------------------------- |
| key           | LightYellow                  | `#N`, `SHA[:7]`, filename, host, IP                         |
| repo-or-host  | LightGreen                   | repo name, host, or `—`                                     |
| glyph + title | state-colored + LightMagenta | state glyph from enriched gh view; `context` line otherwise |
| count         | LightCyan                    | `×N` only when N > 1                                        |

## Navigation

- `↑`/`↓` or `C-p`/`C-n`: move selection (headers are selectable, so `Enter` can drill into a category)
- `→` or `Enter` on category header: drill into that category
- `1`–`9`: jump into Nth non-empty category (query must be empty)
- `←`: drill out (in drilled-in mode)
- `Esc`: drill out (first press) or quit (if already flat)
- `Tab` / `S-Tab`: reserved, no-op
- `?` or `F1`: toggle the modal help overlay. Any key dismisses it (the
  dismissing key is consumed, so it cannot double as a navigation or action
  key). `?` is intercepted before the generic filter-query char handler, so
  it does not type into the search field.
- `C-l`: toggle layout (horizontal/vertical)
- `C-c`: clear query or quit

## Actions

Default `Enter` (on leaf):

- Commands → OSC 52 yank, on every OS. A command is copied to paste, never run and never opened.
- URL categories → **on macOS builds**: `open` (same as `o`). **Elsewhere** (e.g. the Linux devvm, which has no local browser): OSC 52 yank + print URL to stdout
- Servers / IPs → OSC 52 yank of the host

Override keys (query must be empty — lowercase letters otherwise type into search):

- `y` — yank (OSC 52)
- `o` — `open`/`xdg-open`. Inert on Commands rows.
- `g` — `gh <kind> view --web -R OWNER/REPO <id>` (GitHub rows only)

The yank writes the OSC 52 escape directly to `/dev/tty` for herdr to parse out of the pane's pty and forward to the client's clipboard.

## Filtering

Token-based substring match. Tokens split on whitespace; letter/digit boundaries split once per transition. Multi-digit tokens stay whole: PR number `14` must not match `#1` and `#4`.

Category tag `cmd`/`pr`/`issue`/`commit`/`file`/`repo`/`gist`/`blog`/`link`/`server`/`ip` prefixes each row's search string with a `\x1f` separator, so the tag is matched as a whole word and can't leak into titles.

Digit-only tokens match the `key` column only.

## OSC 52 timing

TUI exits → `disable_raw_mode` → `LeaveAlternateScreen` → drop `Terminal` (all inside `tui::run`, before the action is dispatched) → open `/dev/tty` → write `\e]52;c;<base64>` terminated with **BEL** (`\x07`), not ST (`\e\\`) → flush tty → exit.

## Empty state

When scrollback contains no detectable items, the TUI shows a panel reading `No commands, links, servers, or IPs found`, naming the pane it read and how many lines of scrollback it captured. Only `Esc`, `q` or `Ctrl-C` dismiss it, so a stray escape sequence in a fresh popup can't close it before it's read.

## Scrollback capture

`pick-links` scans one pane's scrollback only — no cross-pane, no cross-session, no external sources. The pane is `$HERDR_PANE_ID`, else `$HERDR_ACTIVE_PANE_ID` (what popups get: the pane the key was pressed in), else the layout's focused pane. Scrollback comes from `herdr pane read <id> --source recent-unwrapped --lines 300 --format ansi`.

Depth is **capped at 300 lines**. This keeps results relevant to recent work — a full scrollback produces stale context from days-old sessions that drowns real results in noise.

`recent-unwrapped` joins soft-wrapped lines so URLs that wrapped across terminal rows read back whole. `flatten_ansi` rewrites each OSC 8 hyperlinked span to `text URL` (just `text` when it already shows the URL) and strips every other escape before detection — raw `\x1b` sequences leak through ratatui's cell rendering into the popup pty and corrupt the display. herdr 0.9.1 drops OSC 8 targets from `pane read` (requested upstream in herdrdev/herdr discussion #4235), so `pick-links` guesses the repo for GitHub short refs (`#14`, `chop#14`, `owner/repo#14`, `PR#14`) from the scrollback's GitHub URLs, the pane's working-directory repo, and `~/gits`, skipping ambiguous names; see `src/link_picker/shortref.rs` for the resolution rules.
