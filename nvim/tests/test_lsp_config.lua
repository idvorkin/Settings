local expect = MiniTest.expect
local T = MiniTest.new_set()

-- Neovim finds lsp/<name>.lua by the name passed to vim.lsp.enable().
T["ts_ls picks up its file in lsp/"] = function()
	vim.opt.rtp:append(vim.uv.cwd() .. "/nvim")
	expect.equality(vim.lsp.config.ts_ls.init_options.preferences.disableSuggestions, true)
end

return T
