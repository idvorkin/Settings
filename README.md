# Settings

A place to store my settings/dotFiles/etc, my oldest repository, and wow have I had fun here.

## Y lives in Alfred

The macOS Y implementation and tests now live in
[Igor Tools](https://github.com/idvorkin/alfred). Pull that repository into
`~/gits/alfred` before updating settings. Install uv with `brew install uv`.
The installed `y` command and `py/y.py` forward arguments to the bundled script.
For another checkout or imported workflow, set `IGOR_Y_SCRIPT` to its `y/y.py`.

## Is this one of Igor's machines?

Check that it has the Claude Code skills it needs, and see which apps it lacks:

```sh
./py/install_repos.py doctor          # what is missing; exit 1 if a skill is
./py/install_repos.py doctor --fix    # link the missing skills
./py/install_repos.py install         # clone and install the apps and tools
```

The lists are in `py/install_repos.py`. A Mac with `/opt/facebook` is the work Mac; home-only entries, such as
Live Control, are left off it.

Installing `chop-conventions` also starts a recorder at login (`mac/launchagents/com.idvorkin.machine-doctor.plist`),
which notes once a minute what the Mac is busy with. macOS lists it as Machine Doctor: it runs under a small app of that
name, which needs Xcode's command line tools and an Apple Development signature, or the finished app copied from a Mac
that has them (`~/Applications/Background items/Machine Doctor.app`). To read what it noted:

```sh
~/gits/chop-conventions/skills/machine-doctor/tools/machine_doctor.py report --since 1h
```

It sends no alerts unless that Mac has a script at `~/.config/machine-doctor/alert`, which gets the alert text on stdin.

A Mac that already has a different job keeps it. To replace that one, run `./py/install_repos.py machine-doctor --replace`:
it moves the job's own alert command to that script and keeps a copy of the old job in `~/.local/state/install_repos`. It
names the old job's other settings, which are not carried over.

## Mac apps

Some of what a new Mac gets, each cloned into `~/gits/<repo>` (`./py/install_repos.py list` shows all):

| App                                                                   | What it is                                       | Install                                                                                 |
| --------------------------------------------------------------------- | ------------------------------------------------ | --------------------------------------------------------------------------------------- |
| [Igor Tools](https://github.com/idvorkin/alfred)                      | Alfred workflows, including `y`                  | see above                                                                               |
| [yabai](https://github.com/idvorkin/yabai) (fork)                     | tiling window manager, with macOS 27 fixes       | [build from the fork](https://github.com/idvorkin/alfred#yabai-space-focus-on-macos-27) |
| [Window Sweaters](https://github.com/idvorkin/window-sweaters) (fork) | knitted window borders, plus Focused Window Only | `./scripts/build-app.sh && python3 scripts/install-local.py`                            |
| [Audio Debugger](https://github.com/idvorkin/audio-debugger)          | see and hear how a mic sounds, 20 s replay       | `just install`                                                                          |
| [LCD Timer](https://github.com/idvorkin/lcd-timer)                    | countdown that looks like a gym's LED clock      | `just install`                                                                          |
| [Magic Monitor](https://github.com/idvorkin/magic-monitor-native)     | camera practice mirror with instant replay       | `just install`                                                                          |
| [Hand Control](https://github.com/idvorkin/hand-control)              | hands in the air drive the Mac                   | `just install`; its gesture map is `config/hand-control/control.txt`, linked in         |
| [Live Control](https://github.com/idvorkin/live-control) (home only)   | lets an agent on a call see what is in front     | `just install` |
| [omnifocus_cli](https://github.com/idvorkin/omnifocus_cli)            | OmniFocus from the command line                  | `just global-install`                                                                   |

`just install` copies the app into `/Applications`; `just live-install` links it to the checkout's build instead,
so each rebuild is what opens.

## Y window numbers

Show numbered badges, then target a window by its displayed number:

```sh
y number
y 3
y 3 focus
y 3 close
y 3 zoom
y 3 half
y 3 third
y 3 sixty
y 3 move next
y 3 screenshot
```

`half`, `third`, and `sixty` set one-half, one-third, and two-thirds of a tiled
split. `move` accepts `next`, `prev`, or `recent`; `screenshot` copies the window.

`y 3` defaults to focus. `focus` activates that window; `close` closes that window directly. Alfred also
offers these actions after a number. The mapping lasts for the badge duration
plus five seconds; use `y number --seconds 20` for more time. If the mapping has
expired, run `y number` again. Numbers keep their original window targets even
after another window closes. `y 3 --help` lists the available actions.

## Normal linux

Mostly done via script, contained here:

```bash
cd ~
git clone https://github.com/idvorkin/settings
```

## Alpine Linux (using iSH)

I use ish as my ssh client, with some minor tweaks:

    cd ~
    apk add git vim openssh-client tig ranger zsh
    git clone https://github.com/idvorkin/settings
    ln -s ~/settings/shared/ssh_config ~/.ssh/config

## Windows

**Use WSL Instead**

1. Install chocolatey (new admin window)

   @powershell -NoProfile -ExecutionPolicy Bypass -Command "iex ((new-object net.webclient).DownloadString('https://chocolatey.org/install.ps1'))" && SET PATH=%PATH%;%ALLUSERSPROFILE%\chocolatey\bin

2. Install git (new admin window)

   cinst git

3. Clone settings (new admin window)

   cd \
   git clone https://github.com/idvorkin/settings

Touching Ignore
