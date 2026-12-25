-- Setup
local settings_dir = os.getenv("HOME") .. "/settings/nvim/"
dofile(settings_dir .. "nvim_shared.lua")

local nvim_logic = dofile(settings_dir .. "nvim_logic.lua")

function InsertYouTubeTemplate(url)
	if not url then
		url = vim.fn.getreg("+")
	end
	local template, err = nvim_logic.parse_youtube_url(url)
	if template then
		vim.api.nvim_put({ template }, "c", true, true)
	else
		vim.api.nvim_put({ err }, "c", true, true)
	end
end
-- Make command to remap OpenBrowser to  "<cmd>URLOpenUnderCursor<cr>",
vim.cmd("command! OpenBrowser :URLOpenUnderCursor")
if vim.g.vscode then
	-- Would be nice to have OpenBrowser in vscode
	print("Running in vscode-neovim")
	dofile(settings_dir .. "nvim_vscode.lua")
	return
end

dofile(settings_dir .. "nvim_plugins.lua")
vim.schedule(function()
	print("nvim_plugins done")
end)

require("aerial").setup({
	placement = "edge",
	layout = {
		default_direction = "left",
	},
	-- optionally use on_attach to set keymaps when aerial has attached to a buffer
	on_attach = function(bufnr)
		-- Jump forwards/backwards with '{' and '}'
		vim.keymap.set("n", "{", "<cmd>AerialPrev<CR>", { buffer = bufnr })
		vim.keymap.set("n", "}", "<cmd>AerialNext<CR>", { buffer = bufnr })
		vim.keymap.set("n", "<C-y>", "<cmd>AerialToggle<CR>")
	end,
})

require("telescope").load_extension("aerial")

-- Lets keep extra lua stuff here
require("nvim-web-devicons").get_icons()

--[[ Setup Tree Sitter
Debug w/ :TSInstallInfo
See: https://github.com/MDeiml/tree-sitter-markdown/issues/121

Install Plugins
    :TSInstall markdown_inline
    :TSInstall yaml

]]

-- Bleh lets debug highlighting
-- For VIM highlights
vim.cmd([[
    function! HighlightGroup()
        echo synIDattr(synID(line("."), col("."), 1), "name")
    endfunction
    function! HighlightLinks(group)
        redir => links
        silent highlight
        redir END
        return filter(split(links, '\n'), 'v:val =~ "^' . a:group . '\s\+xxx"')
    endfunction

    " Fix highlighting for markdown
    " highlight link @text.emphasis htmlItalic
    " highlight link @text.strong htmlBold

]])
-- For TS Highlights
--  :TSHighlightCapturesUnderCursor

-- Tree-sitter highlighting via Neovim 0.12+ built-in (no nvim-treesitter plugin).
-- Parsers installed previously by nvim-treesitter remain on disk and are picked up.
-- Inspect with :InspectTree, :Inspect, :EditQuery
vim.api.nvim_create_autocmd("FileType", {
	callback = function(args)
		pcall(vim.treesitter.start, args.buf)
	end,
})

-- mini.nvim modules
require("mini.surround").setup({
	mappings = {
		add = "ys",
		delete = "ds",
		find = "",
		find_left = "",
		highlight = "",
		replace = "cs",
		update_n_lines = "",
	},
	search_method = "cover_or_next",
})
-- Re-enable default Vim `s` (mini.surround shadows it otherwise)
vim.keymap.set({ "n", "x" }, "s", "s", { noremap = true })

require("mini.bracketed").setup() -- unified ]/[ navigation
require("mini.hipatterns").setup({
	highlight = {
		fixme = { pattern = "%f[%w]()FIXME()%f[%W]", group = "MiniHipatternsFixme" },
		hack = { pattern = "%f[%w]()HACK()%f[%W]", group = "MiniHipatternsHack" },
		todo = { pattern = "%f[%w]()TODO()%f[%W]", group = "MiniHipatternsTodo" },
		note = { pattern = "%f[%w]()NOTE()%f[%W]", group = "MiniHipatternsNote" },
	},
})
require("mini.splitjoin").setup() -- gS to split/join arg lists

-- nerdcommenter compat: \cc and \cu now use built-in gc/gcc
vim.keymap.set("n", "<leader>cc", "gcc", { remap = true, desc = "Toggle comment (line)" })
vim.keymap.set("n", "<leader>cu", "gcc", { remap = true, desc = "Toggle comment (line)" })
vim.keymap.set("x", "<leader>cc", "gc", { remap = true, desc = "Toggle comment (selection)" })
vim.keymap.set("x", "<leader>cu", "gc", { remap = true, desc = "Toggle comment (selection)" })

dofile(settings_dir .. "nvim_cmp_copilot.lua")
dofile(settings_dir .. "nvim_git.lua")
dofile(settings_dir .. "nvim_color.lua")

-- Neovim 0.12 built-in features
vim.cmd.packadd("nvim.undotree") -- :Undotree
vim.opt.diffopt:append("inline:word") -- word-level inline diffs

vim.cmd([[
command! -nargs=* ZMT lua ZenModeToggleFunction(<f-args>)
]])

function ZenModeToggleFunction(width)
	if width == nil or width == "" then
		width = "66"
	end
	local width_percentage = tonumber(width) / 100
	Snacks.zen({
		win = {
			width = width_percentage,
		},
	})
end

local hostname = vim.fn.hostname()

function CheckCopilotHost()
	local allowed_hosts = { "ip-172-26-0-134.us-west-2.compute.internal", "igors-Mac-mini.local" }
	local is_allowed = false

	for _, host in ipairs(allowed_hosts) do
		if hostname:lower() == host:lower() then
			is_allowed = true
			break
		end
	end

	if is_allowed then
		vim.schedule(function()
			print("Enabling Copilot on host: " .. hostname)
		end)
	else
		vim.schedule(function()
			print("Disabling  Copilot on host: " .. hostname)
		end)
		vim.cmd("Copilot disable")
	end
end

CheckCopilotHost()

-- RemoteFiles
-- RemoteFiles
vim.cmd([[
  command! IgEndyear edit scp://ec2-user@lightsail//home/ec2-user/gits/igor2/insights/buggingme/end_career.md
]])

local function set_term_colors()
	vim.api.nvim_create_autocmd("TermOpen", {
		callback = function()
			vim.wo.winhl = "Normal:TermBG"
		end,
	})

	vim.cmd("highlight TermBG guibg=#101010")

	local colors = {
		"#2e3436", -- 0:  Black
		"#cc0000", -- 1:  Red
		"#4e9a06", -- 2:  Green
		"#c4a000", -- 3:  Yellow
		"#3465a4", -- 4:  Blue
		"#75507b", -- 5:  Magenta
		"#06989a", -- 6:  Cyan
		"#d3d7cf", -- 7:  White
		"#555753", -- 8:  Bright Black
		"#ef2929", -- 9:  Bright Red
		"#8ae234", -- 10: Bright Green
		"#fce94f", -- 11: Bright Yellow
		"#729fcf", -- 12: Bright Blue
		"#ad7fa8", -- 13: Bright Magenta
		"#34e2e2", -- 14: Bright Cyan
		"#eeeeec", -- 15: Bright White
	}

	for i = 0, 15 do
		vim.g["terminal_color_" .. i] = colors[i + 1]
	end
end
set_term_colors()

-- Run a shell command in a new terminal tab; the tab closes when it exits.
local function terminal_tab(cmd)
	local cwd = vim.fn.getcwd()
	vim.cmd("tabnew")
	local buf = vim.api.nvim_get_current_buf()
	vim.fn.jobstart(cmd, {
		term = true,
		cwd = cwd,
		on_exit = function()
			if vim.api.nvim_buf_is_valid(buf) then
				vim.api.nvim_buf_delete(buf, { force = true })
			end
		end,
	})
	vim.cmd("startinsert")
end

-- " <file>" for a command's optional file argument (% is the current file)
local function file_arg(args)
	return args == "" and "" or " " .. vim.fn.shellescape(vim.fn.expand(args))
end

-- :Tig opens tig status; :Tig <file> (or %) opens that file's history
vim.api.nvim_create_user_command("Tig", function(opts)
	terminal_tab("tig" .. (opts.args == "" and " status" or file_arg(opts.args)))
end, { nargs = "?" })

-- :GitDiff shows all changes through delta; :GitDiff <file> (or %) just that file.
-- Enter closes the tab.
vim.api.nvim_create_user_command("GitDiff", function(opts)
	terminal_tab("git diff" .. file_arg(opts.args) .. " | delta; read _")
end, { nargs = "?" })

-- Add Worknotes to read this directory, very common usecase
-- Establish sshMaster First
vim.cmd("command! WorkNotes :Explore scp://idvorkin@devbox//home/idvorkin/work_notes/")

-- vim.opt.laststatus = 3
vim.schedule(function()
	print("nvim_init.lua loaded")
end)
