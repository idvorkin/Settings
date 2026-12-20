-- Rex config, migrated from tmux, Herdr, Ghostty and iTerm2.

-- tmux (~/.tmux.conf)
rex.bind("ctrl+a>ctrl+a", "pane.send_key", { key = "ctrl+a" }) -- :92
rex.bind("ctrl+a>ctrl+w", "session.switch") -- :123
rex.bind("ctrl+a>n", "client.tab.next") -- tmux default next-window
rex.bind("ctrl+a>p", "client.tab.previous") -- tmux default previous-window

-- Herdr (~/.config/herdr/config.toml)
rex.bind("ctrl+a>r", "client.config.reload") -- :33
rex.mode("resize", { exclusive = true })
rex.bind("resize/enter", "client.mode.exit")
rex.bind("resize/escape", "client.mode.exit")
rex.bind("ctrl+a>shift+r", "client.mode.enter", { name = "resize" }) -- :34
rex.bind("resize/left", "pane.resize", { direction = "left" })
rex.bind("resize/down", "pane.resize", { direction = "down" })
rex.bind("resize/up", "pane.resize", { direction = "up" })
rex.bind("resize/right", "pane.resize", { direction = "right" })
rex.bind("ctrl+a>s", "client.settings") -- :35
rex.bind("ctrl+a>b", "client.sidebar.toggle") -- :36
rex.bind("ctrl+a>w", "session.switch") -- :39
rex.bind("ctrl+a>shift+9", "session.previous") -- :40
rex.bind("ctrl+a>shift+0", "session.next") -- :41
rex.bind("ctrl+a>shift+4", "session.rename") -- :42
rex.bind("ctrl+a>c", "client.tab.new") -- tmux new-window (Herdr :43 was new session; cmd+n still does that)
rex.bind("ctrl+a>shift+d", "session.close") -- :44
rex.bind("ctrl+a>g", "session.switch") -- :46
rex.bind("ctrl+a>shift+n", "client.tab.new") -- :54
rex.bind("ctrl+a>]", "client.tab.next") -- :55
rex.bind("ctrl+a>[", "client.tab.previous") -- :56
rex.bind("ctrl+a>1", "client.tab.goto", { index = 1 }) -- :57
rex.bind("ctrl+a>2", "client.tab.goto", { index = 2 })
rex.bind("ctrl+a>3", "client.tab.goto", { index = 3 })
rex.bind("ctrl+a>4", "client.tab.goto", { index = 4 })
rex.bind("ctrl+a>5", "client.tab.goto", { index = 5 })
rex.bind("ctrl+a>6", "client.tab.goto", { index = 6 })
rex.bind("ctrl+a>7", "client.tab.goto", { index = 7 })
rex.bind("ctrl+a>8", "client.tab.goto", { index = 8 })
rex.bind("ctrl+a>9", "client.tab.goto", { index = 9 })
rex.bind("ctrl+a>,", "client.tab.rename") -- :58
rex.bind("ctrl+a>shift+7", "client.tab.close") -- :59
rex.bind("ctrl+a>shift+5", "pane.split", { direction = "right" }) -- :64
rex.bind("ctrl+a>shift+'", "pane.split", { direction = "down" }) -- :65
rex.bind("ctrl+a>x", "pane.close") -- :66
rex.bind("ctrl+a>z", "pane.zoom") -- :67
rex.bind("ctrl+a>shift+p", "pane.rename") -- :68
rex.bind("ctrl+a>h", "pane.focus", { direction = "left" }) -- :70
rex.bind("ctrl+a>j", "pane.focus", { direction = "down" }) -- :71
rex.bind("ctrl+a>k", "pane.focus", { direction = "up" }) -- :72
rex.bind("ctrl+a>l", "pane.focus", { direction = "right" }) -- :73
rex.bind("ctrl+a>o", "pane.focus_next") -- :75
rex.bind("ctrl+a>ctrl+o", "pane.focus_previous") -- :76
rex.bind("ctrl+a>shift+[", "pane.move", { direction = "left" }) -- :79
rex.bind("ctrl+a>shift+]", "pane.move", { direction = "right" }) -- :80
rex.bind("ctrl+a>shift+k", "pane.move", { direction = "up" }) -- :81
rex.bind("ctrl+a>shift+j", "pane.move", { direction = "down" }) -- :82

-- iTerm2 (GlobalKeyMap 0xd-0x20000: send text "\n")
rex.bind("shift+enter", "pane.send_key", { key = "ctrl+j" })
