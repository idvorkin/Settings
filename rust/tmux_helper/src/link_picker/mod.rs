//! Scrollback link picker — top-level orchestration.
//! See spec docs/superpowers/specs/2026-04-12-scrollback-link-picker-design.md §Execution Flow.

pub mod commands;
pub mod detect;
pub mod enrich;
pub mod shortref;
pub mod tui;

use anyhow::{anyhow, Result};
use std::env;
use std::process::Command;

/// Entry point for `rmux_helper pick-links`. See spec §Execution Flow.
pub fn pick_links(json: bool, enrich_deadline_ms: u64) -> Result<()> {
    let mux = crate::mux::detect();

    // 1. Resolve pane + 2. capture (sync, fallible)
    let (pane_id, raw) = match mux {
        crate::mux::Multiplexer::Tmux => {
            let pane_id = resolve_pane_id()?;
            let raw = capture_pane(&pane_id)?;
            (pane_id, raw)
        }
        crate::mux::Multiplexer::Herdr => {
            let pane_id = resolve_herdr_pane_id()?;
            let raw = herdr_capture_pane(&pane_id)?;
            (pane_id, raw)
        }
        crate::mux::Multiplexer::Unknown => {
            return Err(anyhow!(
                "pick-links: not inside tmux or herdr; nothing to capture"
            ))
        }
    };

    // 3. Detect. Captures carry escapes so OSC 8 link targets survive;
    // flatten them to plain text before anything downstream sees a raw ESC.
    let raw = flatten_ansi(&raw);
    let rows = match mux {
        // herdr drops OSC 8 targets, so `#14` / `chop#14` arrive as bare
        // text; guess their repo. tmux kept the real target above.
        crate::mux::Multiplexer::Herdr => {
            let refs = shortref::ShortRefs::new(&raw, herdr_ref_context(&pane_id));
            detect::parse_with(&raw, &|line, idx| refs.scan(line, idx))
        }
        _ => detect::parse(&raw),
    };

    if json {
        // --json short-circuit: skip enrich + TUI entirely.
        println!("{}", serde_json::to_string(&rows)?);
        return Ok(());
    }

    // 4. Enrich (blocks inside tokio, then drops runtime before TUI)
    let rows = enrich::enrich_rows(rows, enrich_deadline_ms);

    // 5. TUI. An empty result still goes through the TUI: it renders an
    // empty-state panel naming the pane it read. Returning early here
    // instead printed to stderr and exited, which inside a popup is a
    // flash the user cannot read — the popup dies with the message.
    let source = tui::Source {
        pane_id: pane_id.clone(),
        lines: raw.lines().count(),
    };
    let action = tui::run(rows, mux, &source)?;

    // 6-7. Dispatch post-TUI (terminal already restored by tui::run).
    match action {
        tui::Action::Quit => std::process::exit(130),
        tui::Action::Yank(row) => {
            match mux {
                crate::mux::Multiplexer::Herdr => yank_osc52(&row.canonical)?,
                _ => yank_to_clipboard(&row.canonical)?,
            }
            println!("{}", row.canonical);
        }
        tui::Action::Open(row) => open_url(&row.canonical)?,
        tui::Action::GhWeb(row) => gh_web(&row)?,
        tui::Action::Ssh(row) => ssh_host(&row, &pane_id)?,
        tui::Action::SwapToPickTui => {
            use std::os::unix::process::CommandExt;
            // execvp: never returns on success
            let err = Command::new("rmux_helper").arg("pick-tui").exec();
            return Err(anyhow!("exec pick-tui failed: {err}"));
        }
    }
    Ok(())
}

/// Build the argv for `tmux set-buffer -w <payload>`. Pulled out of
/// `yank_to_clipboard` so a unit test can pin the flags across refactors —
/// specifically, that `-w` stays (without it tmux sets only its own
/// internal buffer and skips OSC 52 emission to attached clients, silently
/// breaking the hop to the outer terminal's clipboard), and that `payload`
/// is passed as a single argument so whitespace-containing URLs don't get
/// split.
pub(crate) fn yank_to_clipboard_args(payload: &str) -> Vec<String> {
    vec![
        "set-buffer".to_string(),
        "-w".to_string(),
        payload.to_string(),
    ]
}

/// Push `payload` onto the clipboard via `tmux set-buffer -w`.
///
/// The `-w` flag tells tmux to emit OSC 52 to each attached client's pty;
/// without it, only tmux's internal paste buffer would be set and the
/// escape never reaches the outer terminal. Success here means tmux
/// accepted the command and will queue the escape — it does NOT guarantee
/// the outer terminal actually forwarded OSC 52 to the OS clipboard (some
/// terminal emulators gate OSC 52 writing behind config options).
///
/// Routing clipboard writes through tmux also matches the rest of
/// `rmux_helper`'s architecture — capture-pane, display-message, and
/// new-window all shell out to tmux — so no new dependency is introduced
/// (`pick-links` already fails earlier in `capture_pane` if tmux isn't
/// running).
fn yank_to_clipboard(payload: &str) -> Result<()> {
    let args = yank_to_clipboard_args(payload);
    let status = Command::new("tmux")
        .args(&args)
        .status()
        .map_err(|e| anyhow!("tmux set-buffer failed to spawn: {e}"))?;
    if !status.success() {
        return Err(anyhow!(
            "tmux set-buffer -w returned nonzero: {}",
            status.code().unwrap_or(-1)
        ));
    }
    Ok(())
}

fn open_url(url: &str) -> Result<()> {
    let cmd = if cfg!(target_os = "macos") {
        "open"
    } else {
        "xdg-open"
    };
    Command::new(cmd).arg(url).status()?;
    Ok(())
}

fn gh_web(row: &detect::Row) -> Result<()> {
    use detect::Category as C;
    let subcmd = match row.category {
        C::PullRequest => "pr",
        C::Issue => "issue",
        C::Commit | C::File | C::Repo => {
            // Fall through to plain open — gh doesn't have a generic "view" for these
            return open_url(&row.canonical);
        }
        _ => return Ok(()),
    };
    // row.key is "#N" for PR/Issue — strip "#" for gh arg.
    let id = row.key.trim_start_matches('#');
    // repo_or_host carries only the repo name; owner must come from canonical.
    // canonical is normalized: https://github.com/OWNER/REPO/...
    let owner_repo = row
        .canonical
        .strip_prefix("https://github.com/")
        .map(|s| {
            let mut parts = s.splitn(3, '/');
            let o = parts.next().unwrap_or("");
            let r = parts.next().unwrap_or("");
            format!("{o}/{r}")
        })
        .unwrap_or_else(|| row.repo_or_host.clone());
    Command::new("gh")
        .args([subcmd, "view", id, "-R", &owner_repo, "--web"])
        .status()?;
    Ok(())
}

/// Build the argv for the ssh window. The host came off the screen, so it is
/// its own argument: tmux runs a multi-argument command without a shell.
fn ssh_window_args<'a>(host: &'a str, pane_id: &'a str) -> [&'a str; 8] {
    [
        "new-window",
        "-t",
        pane_id,
        "-c",
        "#{pane_current_path}",
        "ssh",
        "--",
        host,
    ]
}

fn ssh_host(row: &detect::Row, pane_id: &str) -> Result<()> {
    // Use tmux new-window in the originating pane's session.
    let status = Command::new("tmux")
        .args(ssh_window_args(&row.canonical, pane_id))
        .status()?;
    if !status.success() {
        return Err(anyhow!(
            "tmux new-window failed with exit status {}",
            status.code().unwrap_or(-1)
        ));
    }
    Ok(())
}

/// Resolve the tmux pane id to capture. See spec §Scrollback Capture.
fn resolve_pane_id() -> Result<String> {
    if let Ok(p) = env::var("TMUX_PANE") {
        if !p.is_empty() {
            return Ok(p);
        }
    }
    // Fallback: ask tmux directly. Reached from display-popup, which sets
    // TMUX but not TMUX_PANE.
    let out = Command::new("tmux")
        .args(["display-message", "-p", "-t", "#{client_active_pane}", "#{pane_id}"])
        .output()
        .map_err(|e| anyhow!("tmux display-message failed: {e}"))?;
    if !out.status.success() {
        return Err(anyhow!("tmux display-message returned nonzero"));
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

/// History depth (lines above the visible pane top) that pick-links scans.
/// Capped deliberately — on typical dev machines the tmux `history-limit`
/// is several thousand lines, which produces stale context from days-old
/// work and drowns real results in noise. 300 is roughly several screens
/// of recent scrollback, enough to catch "that PR URL I pasted ten minutes
/// ago" without going deeper.
pub(crate) const SCROLLBACK_HISTORY_LINES: u32 = 300;

/// Build the argv for `tmux capture-pane`. Pulled out of `capture_pane` so a
/// unit test can assert the history cap stays in place across refactors.
///
/// `-S -N` starts N lines above the top of the visible pane; `-E -` ends at
/// the bottom of the visible pane. `-J` joins soft-wrapped lines so URLs
/// that wrapped across terminal rows read back whole. `-e` keeps escapes so
/// OSC 8 hyperlinks (`#14` whose target is a PR URL) come back with their
/// target; `flatten_ansi` strips them before the TUI — raw \x1b bytes in
/// ratatui cells corrupt the popup.
pub(crate) fn capture_pane_args(pane_id: &str) -> Vec<String> {
    vec![
        "capture-pane".to_string(),
        "-p".to_string(),
        "-e".to_string(),
        "-J".to_string(),
        "-S".to_string(),
        format!("-{SCROLLBACK_HISTORY_LINES}"),
        "-E".to_string(),
        "-".to_string(),
        "-t".to_string(),
        pane_id.to_string(),
    ]
}

/// Build the argv for `herdr pane read`. The pane id is POSITIONAL and must
/// come first — herdr rejects `pane read --source recent <id>` with
/// "unknown option: <id>". `recent-unwrapped` is herdr's equivalent of
/// tmux's `capture-pane -J`: it joins soft-wrapped lines so a URL that
/// wrapped across terminal rows reads back whole. `--format ansi` mirrors
/// tmux's `-e`: herdr 0.9.1 drops OSC 8 targets from reads, but once it
/// keeps them (herdrdev/herdr discussion #4235) they flow through
/// `flatten_ansi` with no change here.
pub(crate) fn herdr_capture_args(pane_id: &str) -> Vec<String> {
    vec![
        "pane".to_string(),
        "read".to_string(),
        pane_id.to_string(),
        "--source".to_string(),
        "recent-unwrapped".to_string(),
        "--lines".to_string(),
        SCROLLBACK_HISTORY_LINES.to_string(),
        "--format".to_string(),
        "ansi".to_string(),
    ]
}

/// Strip terminal escapes from a capture, keeping OSC 8 link targets.
///
/// A hyperlinked span `ESC]8;;URL ST text ESC]8;; ST` becomes `text URL`
/// (just `text` when it already contains the URL), so detection sees what a
/// click would open — `#14` alone names no repo. Other OSC and CSI
/// sequences (SGR colors) and two-byte escapes are dropped. ST is `ESC \`
/// or BEL.
pub(crate) fn flatten_ansi(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut chars = raw.chars().peekable();
    // Target of the open hyperlink, and where its visible text starts in `out`.
    let mut link: Option<(String, usize)> = None;
    while let Some(c) = chars.next() {
        if c != '\x1b' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some(']') => {
                let mut body = String::new();
                while let Some(b) = chars.next() {
                    if b == '\x07' {
                        break;
                    }
                    if b == '\x1b' {
                        chars.next_if_eq(&'\\');
                        break;
                    }
                    body.push(b);
                }
                let Some(rest) = body.strip_prefix("8;") else {
                    continue;
                };
                // `8;params;URI` — params may be empty or `id=...`.
                let uri = rest.split_once(';').map_or("", |(_, u)| u);
                if let Some((target, start)) = link.take() {
                    if !out[start..].contains(target.as_str()) {
                        out.push(' ');
                        out.push_str(&target);
                    }
                }
                if !uri.is_empty() {
                    link = Some((uri.to_string(), out.len()));
                }
            }
            Some('[') => {
                // CSI: parameter/intermediate bytes, then one final byte.
                for b in chars.by_ref() {
                    if ('\x40'..='\x7e').contains(&b) {
                        break;
                    }
                }
            }
            _ => {} // two-byte escape (e.g. `ESC =`): drop both
        }
    }
    out
}

/// Build the OSC 52 clipboard escape for `text`.
///
/// `ESC ] 52 ; c ; <base64> BEL` — `c` is the clipboard selection. herdr
/// parses this out of the pane's pty and forwards it to the client's OS
/// clipboard, so under herdr this replaces tmux's `set-buffer -w` entirely.
/// No tmux passthrough wrapping: that is a tmux-only concern and this path
/// only runs under herdr.
pub(crate) fn osc52_payload(text: &str) -> Vec<u8> {
    use base64::{engine::general_purpose::STANDARD, Engine as _};
    let mut out = b"\x1b]52;c;".to_vec();
    out.extend_from_slice(STANDARD.encode(text).as_bytes());
    out.push(0x07);
    out
}

/// Write the OSC 52 escape to the controlling terminal.
///
/// `/dev/tty` rather than stdout: stdout may be piped (`pick-links --json`,
/// shell capture), and the escape has to reach the pty herdr is parsing.
fn yank_osc52(payload: &str) -> Result<()> {
    use std::io::Write;
    let mut tty = std::fs::OpenOptions::new()
        .write(true)
        .open("/dev/tty")
        .map_err(|e| anyhow!("cannot open /dev/tty for clipboard write: {e}"))?;
    tty.write_all(&osc52_payload(payload))
        .map_err(|e| anyhow!("failed writing OSC 52 to /dev/tty: {e}"))?;
    tty.flush()
        .map_err(|e| anyhow!("failed flushing OSC 52 to /dev/tty: {e}"))?;
    Ok(())
}

/// Repo hints for `shortref`: the pane's working-directory repo and `~/gits`.
/// Failures just mean fewer refs resolve, never an error.
fn herdr_ref_context(pane_id: &str) -> shortref::RefContext {
    let cwd = crate::mux::herdr_cli(&["pane", "get", pane_id])
        .ok()
        .and_then(|out| serde_json::from_str::<serde_json::Value>(&out).ok())
        .and_then(|v| {
            let pane = &v["result"]["pane"];
            pane["foreground_cwd"]
                .as_str()
                .or_else(|| pane["cwd"].as_str())
                .map(String::from)
        });
    let cwd_repo = cwd.and_then(|dir| {
        let out = Command::new("git")
            .args(["-C", &dir, "remote", "get-url", "origin"])
            .output()
            .ok()?;
        out.status.success().then_some(())?;
        shortref::github_repo_from_remote(String::from_utf8_lossy(&out.stdout).trim())
    });
    shortref::RefContext {
        cwd_repo,
        gits_root: dirs::home_dir().map(|h| h.join("gits")),
    }
}

/// Capture the recent scrollback of `pane_id` via `herdr pane read`.
fn herdr_capture_pane(pane_id: &str) -> Result<String> {
    let args = herdr_capture_args(pane_id);
    let arg_refs: Vec<&str> = args.iter().map(String::as_str).collect();
    crate::mux::herdr_cli(&arg_refs)
}

/// Resolve the herdr pane to capture: the launching pane when herdr set it,
/// otherwise the focused pane. Popups get `HERDR_ENV` but not
/// `HERDR_PANE_ID`, and `C-a L` is bound as a popup — so the fallback is
/// the common path, not the edge case.
/// Choose the herdr pane to capture from the two env vars herdr provides,
/// in precedence order. Pure so the precedence is testable without env
/// mutation, which races across cargo's parallel test threads.
///
/// `HERDR_PANE_ID` is set for a managed pane. Popups do not get it
/// (herdr `src/app/popup.rs`, `without_pane_identity()`) but DO get
/// `HERDR_ACTIVE_PANE_ID` naming the pane that was active when the popup
/// opened — which is exactly the pane whose scrollback the user means.
pub(crate) fn pick_herdr_pane(pane_id: Option<&str>, active_pane_id: Option<&str>) -> Option<String> {
    [pane_id, active_pane_id]
        .into_iter()
        .flatten()
        .find(|v| !v.is_empty())
        .map(str::to_string)
}

fn resolve_herdr_pane_id() -> Result<String> {
    if let Some(p) = pick_herdr_pane(
        env::var("HERDR_PANE_ID").ok().as_deref(),
        env::var("HERDR_ACTIVE_PANE_ID").ok().as_deref(),
    ) {
        return Ok(p);
    }
    // Last resort: infer from the focused pane of the active workspace.
    let layout = crate::mux::fetch_layout(None)?;
    if layout.focused_pane_id.is_empty() {
        return Err(anyhow!(
            "pick-links: herdr reported no focused pane to capture"
        ));
    }
    Ok(layout.focused_pane_id)
}

/// Capture the recent scrollback of `pane_id` via `tmux capture-pane`.
fn capture_pane(pane_id: &str) -> Result<String> {
    let args = capture_pane_args(pane_id);
    let out = Command::new("tmux")
        .args(&args)
        .output()
        .map_err(|e| anyhow!("tmux capture-pane failed to spawn: {e}"))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
        // Include the full argv so e.g. an ancient tmux rejecting `-S -300`
        // surfaces the flag in the error rather than a cryptic
        // "ambiguous option".
        return Err(anyhow!(
            "tmux {} returned nonzero: {err}",
            args.join(" ")
        ));
    }
    Ok(String::from_utf8_lossy(&out.stdout).to_string())
}

#[cfg(test)]
mod orchestration_tests {
    use super::*;

    #[test]
    fn ssh_host_is_a_separate_argument() {
        let args = ssh_window_args("a; b", "%1");
        assert_eq!(args[5..], ["ssh", "--", "a; b"]);
    }

    #[test]
    fn parses_json_output_from_fake_scrollback() {
        let raw = "Merge https://github.com/a/b/pull/1\nssh c-5001\n";
        let rows = detect::parse(raw);
        let json = serde_json::to_string(&rows).unwrap();
        assert!(json.contains("\"category\":\"pull_request\""));
        assert!(json.contains("\"category\":\"server\""));
    }

    #[test]
    fn yank_argv_passes_dash_w_and_single_payload_arg() {
        // Regression guard: if someone drops `-w` the OSC 52 hop to clients
        // silently stops working — tmux would only set its own buffer, no
        // client ever gets the escape, Mac clipboard stays stale. And if
        // payload gets split across multiple args, tmux treats it as a
        // command-line-join which corrupts URLs containing spaces or
        // special chars.
        let args = yank_to_clipboard_args("https://github.com/a/b/pull/1");
        assert_eq!(args[0], "set-buffer");
        assert_eq!(args[1], "-w", "must keep -w for client OSC 52 emission");
        assert_eq!(args[2], "https://github.com/a/b/pull/1");
        assert_eq!(args.len(), 3, "no extra args or stray flags");
    }

    #[test]
    fn yank_argv_passes_payload_with_spaces_as_one_arg() {
        // Payloads can include spaces (context strings, enriched titles).
        // Each must arrive at tmux as ONE argv slot — not split on
        // whitespace.
        let args = yank_to_clipboard_args("hello world with spaces");
        assert_eq!(args.len(), 3);
        assert_eq!(args[2], "hello world with spaces");
    }

    #[test]
    fn capture_pane_caps_history_at_300_lines() {
        // Regression guard: the deliberate 300-line history cap must not
        // silently revert to `-S -` (full history) during refactors.
        // Going deeper surfaced ancient stale context in earlier --json
        // dumps and drowned recent work in noise.
        let args = capture_pane_args("%42");
        let s_idx = args
            .iter()
            .position(|a| a == "-S")
            .expect("capture-pane must pass -S");
        assert_eq!(
            args[s_idx + 1],
            "-300",
            "history depth must stay capped at 300 lines above visible top"
        );
        let e_idx = args
            .iter()
            .position(|a| a == "-E")
            .expect("capture-pane must pass -E");
        assert_eq!(
            args[e_idx + 1],
            "-",
            "end must be bottom of visible pane"
        );
        assert!(args.contains(&"-J".to_string()), "must join wrapped lines");
        assert!(args.contains(&"%42".to_string()), "must target the pane");
        assert!(
            args.iter().any(|a| a == "-e"),
            "must keep escapes so OSC 8 link targets survive capture"
        );
    }

    #[test]
    fn flatten_appends_hidden_link_target() {
        let raw = "see \x1b]8;;https://github.com/o/r/pull/14\x1b\\#14\x1b]8;;\x1b\\ done";
        assert_eq!(
            flatten_ansi(raw),
            "see #14 https://github.com/o/r/pull/14 done"
        );
    }

    #[test]
    fn flatten_accepts_bel_terminator_and_id_param() {
        let raw = "\x1b]8;id=7;https://example.com/x\x07here\x1b]8;;\x07.";
        assert_eq!(flatten_ansi(raw), "here https://example.com/x.");
    }

    #[test]
    fn flatten_does_not_duplicate_visible_url() {
        let url = "https://example.com/a";
        let raw = format!("\x1b]8;;{url}\x1b\\{url}\x1b]8;;\x1b\\");
        assert_eq!(flatten_ansi(&raw), url);
    }

    #[test]
    fn flatten_strips_sgr_and_other_escapes() {
        let raw = "\x1b[1;38;5;2mgreen\x1b[0m \x1b]0;title\x07x\x1b=y";
        assert_eq!(flatten_ansi(raw), "green xy");
    }

    #[test]
    fn hyperlinked_short_ref_is_detected_as_its_pr() {
        let raw = "merged \x1b]8;;https://github.com/idvorkin/chop-conventions/pull/14\x1b\\chop#14\x1b]8;;\x1b\\\n";
        let rows = detect::parse(&flatten_ansi(raw));
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].category, detect::Category::PullRequest);
        assert_eq!(
            rows[0].canonical,
            "https://github.com/idvorkin/chop-conventions/pull/14"
        );
    }

    #[test]
    fn herdr_pane_prefers_pane_id_then_active_pane_id() {
        assert_eq!(pick_herdr_pane(Some("w9:p1"), Some("w2:p3")).as_deref(), Some("w9:p1"));
        // Popups get only HERDR_ACTIVE_PANE_ID — the pane the user pressed
        // the key from, which is the one whose scrollback they mean.
        assert_eq!(pick_herdr_pane(None, Some("w2:p3")).as_deref(), Some("w2:p3"));
        assert_eq!(pick_herdr_pane(Some(""), Some("w2:p3")).as_deref(), Some("w2:p3"));
        assert_eq!(pick_herdr_pane(None, None), None);
        assert_eq!(pick_herdr_pane(Some(""), Some("")), None);
    }

    #[test]
    fn herdr_capture_args_put_pane_id_first_and_cap_history() {
        // herdr's CLI takes the pane id POSITIONALLY, before any flags —
        // `herdr pane read --source recent w9:p1` fails with
        // "unknown option: w9:p1". Regression guard for that arg order.
        let args = herdr_capture_args("w9:p1");
        assert_eq!(args[0], "pane");
        assert_eq!(args[1], "read");
        assert_eq!(args[2], "w9:p1", "pane id must be the first positional");
        let src = args.iter().position(|a| a == "--source").expect("needs --source");
        assert_eq!(
            args[src + 1],
            "recent-unwrapped",
            "must join soft-wrapped lines so wrapped URLs read back whole"
        );
        let lines = args.iter().position(|a| a == "--lines").expect("needs --lines");
        assert_eq!(
            args[lines + 1],
            SCROLLBACK_HISTORY_LINES.to_string(),
            "history depth must come from the shared constant"
        );
    }

    #[test]
    fn osc52_payload_wraps_base64_in_the_clipboard_escape() {
        let bytes = osc52_payload("hi");
        assert_eq!(bytes, b"\x1b]52;c;aGk=\x07".to_vec());
    }

    #[test]
    fn osc52_payload_encodes_spaces_and_non_ascii() {
        // URLs with spaces or unicode must survive the base64 hop intact.
        let text = "https://example.com/a b/\u{e9}";
        let bytes = osc52_payload(text);
        let s = String::from_utf8(bytes).expect("escape is valid utf8");
        let b64 = s
            .strip_prefix("\x1b]52;c;")
            .and_then(|s| s.strip_suffix('\x07'))
            .expect("must be wrapped in the OSC 52 prefix and BEL terminator");
        use base64::{engine::general_purpose::STANDARD, Engine as _};
        let decoded = STANDARD.decode(b64).expect("payload must be valid base64");
        assert_eq!(String::from_utf8(decoded).unwrap(), text);
    }
}
