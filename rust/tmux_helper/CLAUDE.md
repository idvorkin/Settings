# rmux_helper

Two Herdr helpers in one fast Rust binary, bound to keys in `config/herdr/config.toml`. The name dates from when it drove tmux.

## Commands

- `third` - Toggle between even and 1/3-2/3 split; splits first if the tab has one pane. Targets `$HERDR_PANE_ID`'s tab, else the focused one
- `pick-links` - Scrollback command/link/PR/host picker (commands the agent asked you to run are listed first and copied, never run). Yank goes out as OSC 52. **Update `LINK_PICKER_SPEC.md` when its behavior changes**
- `install-completions` - Install shell completions (see below)

## Building

```bash
cargo build            # dev profile — use this while iterating
cargo install --path . --force   # only when smoke-testing via herdr keybindings
```

With `CARGO_TARGET_DIR="$HOME/.cache/cargo-target"` exported (shared/zsh_include.sh),
build output lands in `$CARGO_TARGET_DIR/debug/rmux_helper`, not `./target/`, and all
worktrees share one dependency cache — fresh worktrees build in well under a minute.
The release profile uses thin LTO (fat LTO + codegen-units=1 was the old
distribution profile; it made every rebuild minutes long for no perceptible
runtime win in a subprocess-bound CLI).

## Testing

```bash
cargo test
```

`cargo build` updates `$CARGO_TARGET_DIR` (or `target/` if unset), but herdr keybindings and `$PATH` resolve to `~/.cargo/bin/rmux_helper`. To try a change without installing it, run the built binary by path inside a throwaway `herdr --session <name>`.

Keep decisions in pure functions (`plan_third`, `pick_pane`, `capture_pane_args`) and shell-outs in thin wrappers around `herdr::cli`, so tests need no running herdr.

## Shell completions

### Install

```bash
rmux_helper install-completions              # auto-detects from $SHELL
rmux_helper install-completions --shell zsh  # explicit
rmux_helper install-completions --print-only # dump to stdout for custom install
rmux_helper install-completions --dry-run    # report target path, skip the write
```

`--print-only` and `--dry-run` are mutually exclusive (enforced by clap).
Re-running `install-completions` overwrites the existing file — idempotent.

Installation paths (default):

| Shell               | Path                                                                                                                     |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| zsh                 | `$ZDOTDIR/.zfunc/_rmux_helper` or `$HOME/.zfunc/_rmux_helper`                                                            |
| bash                | `$XDG_DATA_HOME/bash-completion/completions/rmux_helper` or `$HOME/.local/share/bash-completion/completions/rmux_helper` |
| fish                | `$XDG_CONFIG_HOME/fish/completions/rmux_helper.fish` or `$HOME/.config/fish/completions/rmux_helper.fish`                |
| powershell / elvish | no default — use `--print-only` and pipe to your profile                                                                 |

On first zsh install, make sure `~/.zfunc` is in `$fpath` and `autoload -Uz compinit && compinit` has run.

### How it works

Subcommand names, flag names, and static enum values (e.g. `--shell <TAB>`) complete via clap's built-in generation.

The tab-time hook is `clap_complete::CompleteEnv::with_factory(Cli::command).complete()` at the top of `main()`. When the binary is invoked with `COMPLETE=<shell>` in its environment, clap_complete intercepts, writes the shell-specific completion output to stdout, and exits before regular arg parsing. The installed shell script re-invokes the binary with `COMPLETE` set on every tab press, so there is no static snapshot to regenerate on upgrade.

### Dep footprint

Adds `clap_complete = { version = "4", features = ["unstable-dynamic"] }`. The feature flag is required for `CompleteEnv`. The API is marked unstable, so an upgrade may need a code change.
