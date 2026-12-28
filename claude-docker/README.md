# Docker Development Environment

Containers for blog work with Jekyll, Playwright, Claude Code and the tools from this repo,
managed by `claude-docker.py`.

## Quick start

```bash
./claude-docker.py rebuild          # build base, minimal and dev images
./claude-docker.py                  # interactive menu: create, attach, delete
./claude-docker.py --help           # every command
```

Each container is named after its Jekyll port (`C-5000`, `C-5001`, …):

```bash
./claude-docker.py attach 5000            # or C-5000
./claude-docker.py volumes                # list persistent volumes
./claude-docker.py delete C-5000          # keeps its volumes
./claude-docker.py delete C-5000 --volumes
```

## Images

| Tag       | Dockerfile                    | Adds                                                           | Built by           |
| --------- | ----------------------------- | -------------------------------------------------------------- | ------------------ |
| `base`    | `Dockerfile.1-base`           | Ubuntu 25.10, Homebrew                                         | `build-minimal.sh` |
| `minimal` | `Dockerfile.2-stable-minimal` | settings, CLI tools, Claude Code, Jekyll, Playwright, the blog | `build-minimal.sh` |
| `dev`     | `Dockerfile.3-development`    | experiments on top; the default for new containers             | `build-dev.sh`     |

`build-dev.sh` builds the lower layers first when they are missing. Try new tools in the
`dev` layer, then move what works into `minimal`.

## Ports

Container port 4000 (Jekyll) is published on the first free host port from 5000, and 35729
(LiveReload) on the first free one from 35729.

## Host access

- `~/settings`, the directory you ran the script from and this directory are mounted read-only,
  under `/ro_host/` and `/ro_host_docker`.
- API keys on the allowlist in `build_environment` are passed through when set. `GH_TOKEN` falls
  back to 1Password (`op`).
- Claude Code does not use the host's login: sign in once inside the container.

## Inside the container

The user is `developer`, with passwordless sudo.

```bash
cd ~/gits/idvorkin.github.io
just jekyll-serve
just fast-test
just e2e-test
```

If Jekyll does not start, run `bundle install` first.
