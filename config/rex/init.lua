-- Rex config.
-- Nothing here binds ctrl+a: Herdr and tmux run inside Rex and use it as their
-- prefix, so Rex must let it through. Rex's own cmd shortcuts still work.

-- iTerm2 (GlobalKeyMap 0xd-0x20000: send text "\n")
rex.bind("shift+enter", "pane.send_key", { key = "ctrl+j" })
