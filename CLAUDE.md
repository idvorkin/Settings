# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository Overview

This is Igor Dvorkin's personal settings/dotfiles repository - a comprehensive configuration management system for multiple platforms (macOS, Linux/Alpine, Windows/WSL) and development tools. It includes Python CLI utilities, editor configurations, and workflow automation patterns.

## Setup Instructions

### macOS Setup

Run the bootstrap script to install all dependencies:

```bash
./bootstrap.sh
```

Key installation files:

- **Brew packages**: `py/brew_check.py` - every Homebrew formula and cask, by category (Mac-only lists are gated on macOS)
- **Mac-specific setup**: `mac/install.sh` - macOS `defaults` and other non-brew setup
- **Shared setup**: `shared/shared_install.sh` - Cross-platform configurations

### Homebrew Package Management

- **Formulae**: add to a category in `FORMULA_CATEGORIES` (or `MAC_FORMULA_CATEGORIES` for Mac-only) in `py/brew_check.py`
- **Cask applications**: add to a category in `CASK_CATEGORIES` in `py/brew_check.py`
- Run `./py/brew_check.py check` to see what's missing

### Required Packages

Essential packages are installed via Homebrew from `shared/brew_packages.sh`:

- Development tools: `git`, `tmux`, `zsh`, `neovim`
- Language servers: `lua-language-server`, `typos-lsp`
- Python tools: `uv`, `ruff`
- CLI utilities: `bat`, `eza`, `fzf`, `ripgrep`, `fd`
- Git enhancements: `gh`, `lazygit`, `git-delta`

### CocoaPods / Ruby gems PATH

`pod` installed via `gem` lives at `/opt/homebrew/lib/ruby/gems/<ver>/bin/pod`, not in default PATH. Without it, `npx expo prebuild` and `pod install` fail with `spawn pod ENOENT`. Export before running iOS native commands:

```bash
export PATH="/opt/homebrew/lib/ruby/gems/4.0.0/bin:$PATH"
```

### Python Environment Setup

Python tools are managed via UV (`brew install uv`). `py/install_packages.py install`
installs the CLIs in `py/` plus the third-party tools listed at the top of that file.

## Python Development Conventions

### UV Shebang Usage

All Python scripts in `py/` use PEP 723 inline script dependencies — no venv setup required, run directly:

```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "rich", "pydantic"]
# ///
```

The `-S` in `env -S` is required so `env` splits `uv run --script` into multiple args — without it, the kernel passes the whole string as a single argument to `env` and the shebang fails on both macOS and Linux.

### CLI Framework

Use Typer for all command-line interfaces:

```python
import typer
app = typer.Typer(
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    add_completion=False
)
```

### Type Annotations

Always use type annotations with Python 3.13+ style:

```python
def process_items(items: list[str]) -> dict[str, int]:
    return {item: len(item) for item in items}
```

### Data Validation

Use Pydantic for configuration and data validation:

```python
from pydantic import BaseModel, Field

class Config(BaseModel):
    api_key: str = Field(..., description="API key for service")
    timeout: int = Field(30, description="Timeout in seconds")
```

### Terminal Output

Use Rich for enhanced terminal output:

```python
from rich.console import Console
from rich.progress import track

console = Console()
console.print("[green]Success![/green] Operation completed")
```

### Testing Organization

- Test files mirror source structure: `py/foo.py` → `py/test_foo.py`
- Test files are standalone PEP 723 scripts — pytest is declared in the inline `# /// script` block so you can run them directly: `./py/test_foo.py`. No `py/.venv/` setup needed.
- `if __name__ == "__main__": sys.exit(pytest.main([__file__, "-v"]))` at the bottom lets direct execution invoke pytest on the file.
- For CLI commands, inject dependencies via ABC (see `PlatformAdapter` in `py/running_servers.py`) and test with a MockAdapter subclass + `typer.testing.CliRunner`.
- Mock external dependencies; test both success and error cases.
- `just test` runs the nvim lua tests plus the Python test files listed in the `justfile` — a new Python test file must be added there.

## Shared Conventions

This repo follows the conventions in [chop-conventions/dev-inner-loop](https://github.com/idvorkin/chop-conventions/tree/main/dev-inner-loop). Key references:

- [clean-code.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/clean-code.md) — code quality standards
- [clean-commits.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/clean-commits.md) — commit message standards
- [pr-workflow.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/pr-workflow.md) — pull request process
- [guardrails.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/guardrails.md) — safety rules requiring user approval
- [repo-modes.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/repo-modes.md) — AI-tools vs human-supervised modes (this repo is human-supervised: no direct pushes to main)
- [retros.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/retros.md) — periodic retrospective process
- [running-commands.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/running-commands.md) — command-line conventions

Superseded by skills — use the skill, not a convention doc:

- **Before implementing** → `superpowers:brainstorming` skill
- **Bug investigation** → `superpowers:systematic-debugging` skill

## Collaboration Preferences

- **Multi-task plans use subagent-driven execution with max parallelization.** Batch cohesive tasks that share files into a single implementer dispatch (e.g. all enrichment files in one go); fire spec + quality reviewers in parallel per task; fall back to inline only for trivial touch-ups.
- **When a popup/TUI bug is reported, reproduce it yourself first** via the backgrounded `tmux display-popup -E "cmd; echo \$? >/tmp/done" &` recipe (see `### Tmux popup/bind-key gotchas`). Don't ask the user to re-test until you've narrowed the failure locally.

## Guardrails

See [chop-conventions/dev-inner-loop/guardrails.md](https://github.com/idvorkin/chop-conventions/blob/main/dev-inner-loop/guardrails.md).

- Never remove failing tests without explicit "YES" approval
- Never push to main directly - use feature branches and PRs
- Never force push - can destroy history
- Never merge PRs without human review

## Code Quality Standards

### Clean Code Principles

- **DRY (Don't Repeat Yourself)**: Extract common logic into functions
- **Early Returns**: Exit functions early to reduce nesting
- **Minimize Nesting**: Keep nesting under 3 levels
- **Use Const and Types**: Leverage type system for safety
- **Humble Objects**: Keep objects simple with single responsibilities

### Pre-commit Hooks

The repository uses these linters (configured in .pre-commit-config.yaml):

- **Python**: Ruff (linting and formatting)
- **JavaScript/TypeScript**: Biome
- **Markdown**: Prettier
- **Lua**: StyLua
- **YAML/JSON**: Dasel validation

## Git Workflow

### Commit Practices

- **Clean Commits**: Each commit should be atomic and complete
- **Logical Separation**: Separate functional changes from formatting
- **Descriptive Messages**: Use conventional commit format when applicable
- **No Merge Commits**: Use rebase for clean history
- **Explicit Staging**: NEVER use `git add -A` or `git add .` - always add files explicitly by name

### Pull Request Workflow

1. Create issue first using `gh issue create`
2. Create branch from issue
3. Make changes following conventions
4. Create PR using `gh pr create`
5. Link PR to issue

### Push Access

The AI tools account (`idvorkin-ai-tools`) may not have push access to all repos. If a direct push is denied, push from a fork instead:

```bash
gh repo fork --remote-name fork
git push fork <branch-name>
gh pr create --head idvorkin-ai-tools:<branch-name>
```

## devvm Environment (OrbStack Linux VM)

Claude sometimes runs on the Mac host, sometimes inside the "devvm" — an OrbStack Linux VM reachable over Tailscale as `c-NNNN`. **Check which environment you're in before applying the rules below**, because they only hold inside the devvm:

```bash
# Check: are we in the devvm?
[ "$(whoami)" = "developer" ] && uname -r | grep -q orbstack && echo "devvm" || echo "not devvm (Mac host or other)"
```

If the check prints `devvm`, the following non-obvious constraints apply. If it prints `not devvm`, ignore this whole section — standard macOS rules apply instead.

- **PID 1 is `sh -c 'while true; do tmux...'`, NOT systemd.** `systemd-run`, `systemctl`, and sysv `/etc/rc*.d` all fail — nothing executes them on boot.
- **`/sys/fs/cgroup` is mounted `ro,nsdelegate`.** `remount,rw` is denied even for root. No in-VM cgroup writes; VM-level caps must be set Mac-side via `orb config set cpu N`.
- **User services bootstrap from `~/.zshrc`** via the idempotent `pgrep + setsid` pattern — see the tailscaled, etserver, and cpu-watchdog blocks. New background services go there too.
- **`ps` is aliased to `procs` and `top` to `btm`.** Use `/usr/bin/ps` and `/usr/bin/top` for standard flags like `--sort=-%cpu` or `-bn2 -d1`.
- **`pgrep` without `-f` silently truncates to 15-char name matches** — always use `-f` and anchor the pattern: `pgrep -f 'bin/myscript.sh$'`, not `pgrep -f myscript`.

## Terminal Command Conventions

### Important Usage Notes

- Use `/bin/cat` when encountering pager issues with commands
- Run Python scripts directly via shebang: `./script.py` (not `python script.py`)
- For UV-managed scripts: `uv run script.py`
- Use `&` for background processes to avoid blocking

## Development Commands

### Common Tasks

```bash
# Run tests
just test

# Install/update the py/ CLIs
just global-install

# Run pre-commit checks
pre-commit run --all-files

# Bootstrap settings (platform-specific)
./bootstrap.sh
```

### Adding Tmux Commands

Tmux commands live in the Rust `rmux_helper` (`rust/tmux_helper/`, see its `CLAUDE.md`);
`py/tmux_helper.py` only starts the `servers` session.

1. Add a variant to `Commands` in `rust/tmux_helper/src/main.rs`, with tests; install with `just rinstall`.
2. In `shared/.tmux.conf`, add a `bind-key` and/or the next free `command-alias[N]`, and a line in the help comment at the top. TUIs need `display-popup -E`, not `run-shell`.
3. Reload: `prefix + r`.

The picker (`C-a w`, `rmux_helper pick-tui`) is specified in `rust/tmux_helper/PICKER_SPEC.md`, the link picker (`C-a L`) in `LINK_PICKER_SPEC.md` beside it.

### Tmux popup/bind-key gotchas

- **`#{pane_id}` in a `display-popup -E` command argument is NOT reliably format-expanded** from a bind-key context. Don't embed it — resolve at runtime via `tmux display-message -p -t '#{client_active_pane}' '#{pane_id}'` inside the invoked command.
- **Test a popup-bound TUI non-interactively:** `tmux display-popup -E "cmd; echo \$? >/tmp/done" &; sleep 2; /bin/cat /tmp/done`. No `done` file = TUI alive and blocking on input; anything else = early exit with the captured code.

## File Organization

`py/` holds the Python CLIs, each with a UV shebang and Typer. `py/pyproject.toml` lists the ones installed as commands.

## Important Warnings

- NEVER create files unless absolutely necessary
- ALWAYS prefer editing existing files
- NEVER proactively create documentation files (*.md) unless explicitly requested
- Follow existing patterns in the codebase rather than introducing new ones

## Architecture Overview

This repository implements infrastructure-as-code principles with:

- Platform-specific configurations in dedicated directories (`/mac`, `/windows`, `/alpine`)
- Shared configurations in `/shared` (git, zsh, tmux, ssh)
- Application configs in `/config` (herdr, ghostty, bat, yazi, mpv, etc.)
- Neovim configuration in `/nvim` with Lua-based plugin management

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:970c3bf2 -->

## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   bd dolt push
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**

- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.

<!-- END BEADS INTEGRATION -->
