//! The `herdr` CLI shell and its `pane layout` JSON shape, shared by `third`
//! and `pick-links`.

use anyhow::{bail, Context, Result};
use serde::Deserialize;
use std::process::Command;

#[derive(Deserialize, Debug)]
pub struct LayoutResponse {
    pub result: LayoutResult,
}

#[derive(Deserialize, Debug)]
pub struct LayoutResult {
    pub layout: TabLayout,
}

#[derive(Deserialize, Debug)]
pub struct TabLayout {
    #[serde(default)]
    pub focused_pane_id: String,
    pub panes: Vec<PaneEntry>,
    #[serde(default)]
    pub splits: Vec<SplitEntry>,
}

#[derive(Deserialize, Debug)]
pub struct PaneEntry {
    pub pane_id: String,
    pub rect: Rect,
}

#[derive(Deserialize, Debug)]
pub struct SplitEntry {
    pub direction: String,
    pub ratio: f64,
}

#[derive(Deserialize, Debug, Clone, Copy)]
pub struct Rect {
    pub x: i64,
    pub y: i64,
}

pub fn cli(args: &[&str]) -> Result<String> {
    let out = Command::new("herdr")
        .args(args)
        .output()
        .context("failed to run `herdr` — is it installed and on PATH?")?;
    if !out.status.success() {
        bail!(
            "herdr {:?} failed: {}",
            args,
            String::from_utf8_lossy(&out.stderr).trim()
        );
    }
    Ok(String::from_utf8_lossy(&out.stdout).to_string())
}

pub fn fetch_layout(pane: Option<&str>) -> Result<TabLayout> {
    let mut args = vec!["pane", "layout"];
    if let Some(p) = pane {
        args.extend(["--pane", p]);
    }
    // Without --pane, herdr reports the focused tab — correct for a
    // keybinding or popup, which is where pane identity is absent.
    let json = cli(&args)?;
    let resp: LayoutResponse =
        serde_json::from_str(&json).context("unexpected JSON from `herdr pane layout`")?;
    Ok(resp.result.layout)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn layout_json_exposes_focused_pane_id() {
        // Captured verbatim from `herdr pane layout` on 2026-08-02.
        let json = r#"{"id":"cli:pane:layout","result":{"layout":{"area":{"height":56,"width":170,"x":18,"y":1},"focused_pane_id":"w9:p1","panes":[{"focused":true,"pane_id":"w9:p1","rect":{"height":56,"width":170,"x":18,"y":1}}],"splits":[],"tab_id":"w9:t1","workspace_id":"w9","zoomed":false},"type":"pane_layout"}}"#;
        let layout = serde_json::from_str::<LayoutResponse>(json)
            .expect("layout JSON should parse")
            .result
            .layout;
        assert_eq!(layout.focused_pane_id, "w9:p1");
        assert_eq!(layout.panes.len(), 1);
    }
}
