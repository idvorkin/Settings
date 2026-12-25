mod herdr;
mod link_picker;
mod third;

use anyhow::{Context, Result};
use clap::{Parser, Subcommand, ValueEnum};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

pub const VERSION: &str = concat!(env!("CARGO_PKG_VERSION"), " (", env!("GIT_HASH"), ")");

/// Herdr helpers: a pane layout toggle and a scrollback link picker.
/// Bound to keys in config/herdr/config.toml.
///
/// Source: https://github.com/idvorkin/settings
#[derive(Parser)]
#[command(name = "rmux_helper", version = VERSION)]
struct Cli {
    #[command(subcommand)]
    command: Option<Commands>,
}

#[derive(Subcommand)]
enum Commands {
    /// Toggle between an even and a 1/3-2/3 split (splits first if there is one pane)
    Third,
    /// TUI picker for commands, links, servers, and IPs in the current pane's scrollback
    PickLinks {
        /// Emit JSON of detected items to stdout and exit (no TUI)
        #[arg(long)]
        json: bool,
        /// Enrichment deadline in milliseconds (0 disables gh enrichment)
        #[arg(long, default_value_t = 3000)]
        enrich_deadline_ms: u64,
    },
    /// Install shell completions for rmux_helper.
    ///
    /// Writes a shell-specific completion script to the conventional location for
    /// the target shell and prints a one-line confirmation.
    InstallCompletions {
        /// Target shell. Defaults to auto-detection from `$SHELL`.
        #[arg(long, value_enum)]
        shell: Option<CompletionShell>,
        /// Print the completion script to stdout instead of writing a file.
        #[arg(long, conflicts_with = "dry_run")]
        print_only: bool,
        /// Report the target path and skip the write. Useful for scripting.
        #[arg(long)]
        dry_run: bool,
    },
}

// ---------------------------------------------------------------------------
// Shell completions
// ---------------------------------------------------------------------------

/// Shells for which `install-completions` knows a conventional install path
/// and writes a completion script. `Powershell` and `Elvish` are accepted for
/// `--print-only` use but do not have a default install path (noted in docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq, ValueEnum)]
enum CompletionShell {
    Zsh,
    Bash,
    Fish,
    Powershell,
    Elvish,
}

impl CompletionShell {
    fn as_str(self) -> &'static str {
        match self {
            Self::Zsh => "zsh",
            Self::Bash => "bash",
            Self::Fish => "fish",
            Self::Powershell => "powershell",
            Self::Elvish => "elvish",
        }
    }
}

/// Pure function: map a `$SHELL`-style string (e.g. `/bin/zsh`, `fish`) to
/// a `CompletionShell`. Returns `None` on unknown/empty input so the caller
/// can emit a helpful `--shell` suggestion.
fn detect_shell_from_env(shell: Option<&str>) -> Option<CompletionShell> {
    let s = shell?;
    let basename = s.rsplit('/').next().unwrap_or(s).trim();
    if basename.is_empty() {
        return None;
    }
    match basename {
        "zsh" => Some(CompletionShell::Zsh),
        "bash" => Some(CompletionShell::Bash),
        "fish" => Some(CompletionShell::Fish),
        "pwsh" | "powershell" => Some(CompletionShell::Powershell),
        "elvish" => Some(CompletionShell::Elvish),
        _ => None,
    }
}

/// Environment snapshot used by `completion_install_path`. Extracted to a
/// struct so tests can inject values without mutating the real process env.
#[derive(Debug, Default, Clone)]
struct EnvSnapshot {
    pub home: Option<String>,
    pub zdotdir: Option<String>,
    pub xdg_data_home: Option<String>,
    pub xdg_config_home: Option<String>,
}

impl EnvSnapshot {
    fn from_env() -> Self {
        Self {
            home: std::env::var("HOME").ok(),
            zdotdir: std::env::var("ZDOTDIR").ok(),
            xdg_data_home: std::env::var("XDG_DATA_HOME").ok(),
            xdg_config_home: std::env::var("XDG_CONFIG_HOME").ok(),
        }
    }
}

/// Resolve the conventional install path for a shell's `rmux_helper`
/// completion file. Returns `None` for shells without a default location
/// (powershell / elvish) or when `$HOME` is unset and no XDG override is
/// available.
fn completion_install_path(shell: CompletionShell, env: &EnvSnapshot) -> Option<PathBuf> {
    match shell {
        CompletionShell::Zsh => {
            let base = env
                .zdotdir
                .as_deref()
                .or(env.home.as_deref())
                .map(PathBuf::from)?;
            Some(base.join(".zfunc").join("_rmux_helper"))
        }
        CompletionShell::Bash => {
            let base = if let Some(x) = env.xdg_data_home.as_deref() {
                PathBuf::from(x)
            } else {
                let home = env.home.as_deref()?;
                PathBuf::from(home).join(".local").join("share")
            };
            Some(
                base.join("bash-completion")
                    .join("completions")
                    .join("rmux_helper"),
            )
        }
        CompletionShell::Fish => {
            let base = if let Some(x) = env.xdg_config_home.as_deref() {
                PathBuf::from(x)
            } else {
                let home = env.home.as_deref()?;
                PathBuf::from(home).join(".config")
            };
            Some(
                base.join("fish")
                    .join("completions")
                    .join("rmux_helper.fish"),
            )
        }
        CompletionShell::Powershell | CompletionShell::Elvish => None,
    }
}

/// Friendly post-install note per shell — printed on successful write so the
/// user knows what (if anything) they need to do to activate completions.
fn completion_friendly_note(shell: CompletionShell) -> &'static str {
    match shell {
        CompletionShell::Zsh => {
            "Make sure ~/.zfunc is in your $fpath and `autoload -Uz compinit && compinit` has run. Typically added to ~/.zshrc."
        }
        CompletionShell::Bash => {
            "Sourced automatically if bash-completion is installed (apt install bash-completion on Debian/Ubuntu, brew install bash-completion@2 on macOS)."
        }
        CompletionShell::Fish => "Loaded automatically on next fish shell start.",
        CompletionShell::Powershell | CompletionShell::Elvish => {
            "Pipe the output to your shell's profile; no default install path."
        }
    }
}

/// Generate the dynamic-completion registration script for a shell. Invokes
/// the current binary with `COMPLETE=<shell>` which `clap_complete`'s
/// `CompleteEnv` intercepts and emits the script on stdout.
///
/// The script is a small wrapper that calls back into this binary at tab-time
/// with `COMPLETE=<shell> <args>`, so completions never go stale on upgrade.
fn generate_completion_script(shell: CompletionShell) -> Result<String> {
    let exe = std::env::current_exe().context("failed to locate rmux_helper binary")?;
    let output = Command::new(&exe)
        .env("COMPLETE", shell.as_str())
        .output()
        .with_context(|| {
            format!(
                "failed to spawn {} for completion generation",
                exe.display()
            )
        })?;
    if !output.status.success() {
        anyhow::bail!(
            "rmux_helper exited {} while generating {} completions: {}",
            output.status,
            shell.as_str(),
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    Ok(String::from_utf8_lossy(&output.stdout).into_owned())
}

fn install_completions_cmd(
    shell: Option<CompletionShell>,
    print_only: bool,
    dry_run: bool,
) -> Result<()> {
    let resolved = match shell {
        Some(s) => s,
        None => {
            let env_shell = std::env::var("SHELL").ok();
            detect_shell_from_env(env_shell.as_deref()).ok_or_else(|| {
                anyhow::anyhow!(
                    "could not detect shell from $SHELL (got {:?}); pass --shell zsh|bash|fish|powershell|elvish",
                    env_shell
                )
            })?
        }
    };

    let script = generate_completion_script(resolved)?;

    if print_only {
        print!("{}", script);
        return Ok(());
    }

    let env = EnvSnapshot::from_env();
    let target = completion_install_path(resolved, &env).ok_or_else(|| {
        anyhow::anyhow!(
            "no default install path for {}; re-run with --print-only and pipe to your shell's profile",
            resolved.as_str()
        )
    })?;

    if dry_run {
        println!(
            "would install {} completions to {}",
            resolved.as_str(),
            target.display()
        );
        return Ok(());
    }

    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent)
            .with_context(|| format!("failed to create completion dir {}", parent.display()))?;
    }
    fs::write(&target, &script).with_context(|| format!("failed to write {}", target.display()))?;
    println!(
        "installed {} completions to {}",
        resolved.as_str(),
        target.display()
    );
    println!("note: {}", completion_friendly_note(resolved));
    Ok(())
}

fn main() -> Result<()> {
    // Intercept completion requests (COMPLETE=<shell> rmux_helper ...). When
    // the env var is set clap_complete handles the request and exits; when
    // unset this is a no-op and we proceed to regular arg parsing.
    clap_complete::CompleteEnv::with_factory(|| {
        use clap::CommandFactory;
        Cli::command()
    })
    .complete();

    let cli = Cli::parse();

    match cli.command {
        Some(Commands::Third) => third::cmd(),
        Some(Commands::PickLinks {
            json,
            enrich_deadline_ms,
        }) => link_picker::pick_links(json, enrich_deadline_ms),
        Some(Commands::InstallCompletions {
            shell,
            print_only,
            dry_run,
        }) => install_completions_cmd(shell, print_only, dry_run),
        None => {
            // Show help when no command given
            use clap::CommandFactory;
            Cli::command().print_long_help()?;
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_detect_shell_from_env_basenames() {
        assert_eq!(
            detect_shell_from_env(Some("/bin/zsh")),
            Some(CompletionShell::Zsh)
        );
        assert_eq!(
            detect_shell_from_env(Some("/usr/bin/bash")),
            Some(CompletionShell::Bash)
        );
        assert_eq!(
            detect_shell_from_env(Some("fish")),
            Some(CompletionShell::Fish)
        );
        assert_eq!(
            detect_shell_from_env(Some("/opt/homebrew/bin/pwsh")),
            Some(CompletionShell::Powershell)
        );
        assert_eq!(
            detect_shell_from_env(Some("elvish")),
            Some(CompletionShell::Elvish)
        );
    }

    #[test]
    fn test_detect_shell_from_env_rejects_unknown_and_empty() {
        assert_eq!(detect_shell_from_env(Some("/weird/custom")), None);
        assert_eq!(detect_shell_from_env(Some("")), None);
        assert_eq!(detect_shell_from_env(None), None);
    }

    #[test]
    fn test_completion_install_path_zsh_uses_zdotdir_when_set() {
        let env = EnvSnapshot {
            home: Some("/home/user".into()),
            zdotdir: Some("/home/user/dotfiles/zsh".into()),
            ..Default::default()
        };
        let p = completion_install_path(CompletionShell::Zsh, &env).unwrap();
        assert_eq!(
            p,
            PathBuf::from("/home/user/dotfiles/zsh/.zfunc/_rmux_helper")
        );
    }

    #[test]
    fn test_completion_install_path_zsh_falls_back_to_home() {
        let env = EnvSnapshot {
            home: Some("/home/user".into()),
            ..Default::default()
        };
        let p = completion_install_path(CompletionShell::Zsh, &env).unwrap();
        assert_eq!(p, PathBuf::from("/home/user/.zfunc/_rmux_helper"));
    }

    #[test]
    fn test_completion_install_path_bash_respects_xdg_data_home() {
        let env = EnvSnapshot {
            home: Some("/home/user".into()),
            xdg_data_home: Some("/custom/data".into()),
            ..Default::default()
        };
        let p = completion_install_path(CompletionShell::Bash, &env).unwrap();
        assert_eq!(
            p,
            PathBuf::from("/custom/data/bash-completion/completions/rmux_helper")
        );
    }

    #[test]
    fn test_completion_install_path_bash_default_xdg() {
        let env = EnvSnapshot {
            home: Some("/home/user".into()),
            ..Default::default()
        };
        let p = completion_install_path(CompletionShell::Bash, &env).unwrap();
        assert_eq!(
            p,
            PathBuf::from("/home/user/.local/share/bash-completion/completions/rmux_helper")
        );
    }

    #[test]
    fn test_completion_install_path_fish_respects_xdg_config_home() {
        let env = EnvSnapshot {
            home: Some("/home/user".into()),
            xdg_config_home: Some("/custom/cfg".into()),
            ..Default::default()
        };
        let p = completion_install_path(CompletionShell::Fish, &env).unwrap();
        assert_eq!(
            p,
            PathBuf::from("/custom/cfg/fish/completions/rmux_helper.fish")
        );
    }

    #[test]
    fn test_completion_install_path_fish_default() {
        let env = EnvSnapshot {
            home: Some("/home/user".into()),
            ..Default::default()
        };
        let p = completion_install_path(CompletionShell::Fish, &env).unwrap();
        assert_eq!(
            p,
            PathBuf::from("/home/user/.config/fish/completions/rmux_helper.fish")
        );
    }

    #[test]
    fn test_completion_install_path_powershell_none() {
        let env = EnvSnapshot {
            home: Some("/home/user".into()),
            ..Default::default()
        };
        assert_eq!(
            completion_install_path(CompletionShell::Powershell, &env),
            None
        );
        assert_eq!(completion_install_path(CompletionShell::Elvish, &env), None);
    }

    #[test]
    fn test_completion_install_path_no_home_no_xdg_returns_none() {
        // $HOME unset with no XDG override -> can't resolve zsh/bash/fish path.
        let env = EnvSnapshot::default();
        assert_eq!(completion_install_path(CompletionShell::Zsh, &env), None);
        assert_eq!(completion_install_path(CompletionShell::Bash, &env), None);
        assert_eq!(completion_install_path(CompletionShell::Fish, &env), None);
    }

    #[test]
    fn test_install_completions_cli_parses_conflicting_flags() {
        // --print-only and --dry-run are mutually exclusive; clap should reject.
        use clap::Parser;
        let result = Cli::try_parse_from([
            "rmux_helper",
            "install-completions",
            "--shell",
            "zsh",
            "--print-only",
            "--dry-run",
        ]);
        assert!(result.is_err(), "expected conflicts_with to reject this");
    }

    #[test]
    fn test_install_completions_cli_rejects_unknown_shell() {
        use clap::Parser;
        let result = Cli::try_parse_from([
            "rmux_helper",
            "install-completions",
            "--shell",
            "nosuchshell",
        ]);
        assert!(result.is_err(), "unknown shell should be rejected by clap");
    }
}
