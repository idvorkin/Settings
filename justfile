# Justfile for running tests
default:
    @just --list

# Fast tests - called by pre-commit
fast-test:
    @nvim -l nvim/tests/minit.lua

# All tests
test:
    @nvim -l nvim/tests/minit.lua
    ./py/test_chop.py -q
    ./py/test_dotfiles.py -q
    ./py/test_awake.py -q
    ./py/test_airpods.py -q
    ./py/test_running_servers.py -q
    ./py/test_install_repos.py -q
    ./py/test_shell_config.py -q
    ./py/test_post_merge_hook.py -q
    ./py/test_brew_check.py -q
    ./py/test_lg_display.py -q
    ./mac/test_wispr_hands_free.py -q
    python3 py/test_y_launcher.py
    ./py/test_gmail_reader.py -q
    ./claude-docker/test_claude_docker.py -q
    cd rust/tmux_helper && cargo test --quiet

# Install locally and globally
install:
    @cd py && uv venv --allow-existing
    @cd py && uv pip install --upgrade --editable .

global-install: install
    @cd py && uv tool install --force  --editable .

# Wire up git hooks and build all tools
setup:
    ln -sf ../../shared/settings-git-hooks/post-merge .git/hooks/post-merge
    just global-install
    just rinstall

# Install rmux_helper (skips rebuild if already up-to-date)
rinstall:
    #!/usr/bin/env bash
    set -euo pipefail
    cd rust/tmux_helper
    current_hash=$(git rev-parse --short HEAD)
    # The whole status, not `| head -n1`: under pipefail, head closing early SIGPIPEs git.
    dirty=$(git status --porcelain -- .)
    installed_version=$(rmux_helper --version 2>/dev/null || echo "")
    if [[ -z "$dirty" && "$installed_version" == *"$current_hash"* ]]; then
        echo "rmux_helper already up-to-date ($current_hash)"
    else
        echo "Building and installing rmux_helper ($current_hash${dirty:+ +dirty})..."
        cargo install --path . --force
    fi

