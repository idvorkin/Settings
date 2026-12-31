# Claude Code settings

Snapshots of settings from `~/.claude/settings.json` worth carrying between machines.

**These are optional.** Nothing installs them automatically. On each machine, decide which ones fit and merge only those. Some may not apply: a plugin you don't use there, a model you don't have access to, or a display preference that doesn't suit that terminal.

## Files

| File                     | What's in it                                                                                                                           |
| ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| `spinner-verbs.json`     | `spinnerVerbs`: the words shown while Claude works ("Thinking…"), drawn from [the eulogy](https://idvork.in/eulogy), `/joy` and `/magic`. |
| `settings.portable.json` | `advisorModel`, `tui`, `theme`, `agentPushNotifEnabled`, `env`, `enabledPlugins`, `extraKnownMarketplaces`.                            |

## Deliberately left out

- **`hooks`**: they call `~/.config/iterm2/it2` and `~/.claude/hooks/herdr-agent-state.sh`, which only exist on machines with iTerm2 and herdr set up.
- **`autoMode.environment`**: generated for each machine and repo; copying it between machines carries over the wrong trusted repo.

## Merging one in

jq's `*` merges objects key by key, so plugins you already have stay enabled. Arrays are replaced outright, so your existing spinner verb list is overwritten:

```bash
cp ~/.claude/settings.json ~/.claude/settings.json.bak
jq -s '.[0] * .[1]' ~/.claude/settings.json config/claude/spinner-verbs.json > /tmp/s.json \
  && mv /tmp/s.json ~/.claude/settings.json
```

To keep Claude's built-in verbs alongside these, change `"mode": "replace"` to `"append"`.

## Refreshing the snapshot

```bash
jq '{spinnerVerbs}' ~/.claude/settings.json > config/claude/spinner-verbs.json
jq '{advisorModel, tui, theme, agentPushNotifEnabled, env, enabledPlugins, extraKnownMarketplaces}' \
  ~/.claude/settings.json > config/claude/settings.portable.json
```
