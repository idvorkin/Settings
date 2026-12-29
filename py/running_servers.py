#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "rich"]
# ///
"""
Server discovery and management.

Finds running servers by open ports, maps them to directories and processes.
Works on both Linux and macOS.
"""

import json
import os
import platform
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Iterator
from functools import cached_property
from pathlib import Path

import typer
from rich.console import Console

# Bump when adding a capability a caller may need to gate on. 0.2.0 introduced
# the `run` subcommand (port-conflict-aware launching); the blog's jekyll-serve
# recipe requires `running-servers version` >= 0.2.0.
__version__ = "0.2.0"

app = typer.Typer(
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    add_completion=False,
)
console = Console()
err_console = Console(stderr=True)


# --- Platform Adapter (Humble Object) ---


class PlatformAdapter(ABC):
    """Abstract interface for platform-specific process inspection."""

    @abstractmethod
    def get_listening_ports(self) -> dict[int, int]:
        """Return map of port -> pid for listening TCP ports."""
        ...

    @abstractmethod
    def get_process_cwd(self, pid: int) -> Path | None:
        """Get the current working directory of a process."""
        ...

    @abstractmethod
    def get_process_name(self, pid: int) -> str | None:
        """Get the process name/command."""
        ...

    @abstractmethod
    def get_process_cmdline(self, pid: int) -> str | None:
        """Get the full command line."""
        ...

    @abstractmethod
    def get_parent_pid(self, pid: int) -> int | None:
        """Get the parent process ID."""
        ...

    def get_process_tree(self, pid: int, max_depth: int = 5) -> list[dict]:
        """Get the process tree (ancestors) for a pid."""
        tree = []
        current_pid = pid
        for _ in range(max_depth):
            name = self.get_process_name(current_pid)
            if not name:
                break
            cmdline = self.get_process_cmdline(current_pid)
            tree.append(
                {
                    "pid": current_pid,
                    "name": name,
                    "cmdline": cmdline or name,
                }
            )
            ppid = self.get_parent_pid(current_pid)
            if not ppid or ppid == current_pid or ppid <= 1:
                break
            current_pid = ppid
        return tree


class LinuxAdapter(PlatformAdapter):
    """Linux implementation using /proc and ss."""

    def get_listening_ports(self) -> dict[int, int]:
        ports = {}
        try:
            result = subprocess.run(
                ["ss", "-tlnp"],
                capture_output=True,
                text=True,
            )
            for line in result.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 6:
                    addr = parts[3]
                    if ":" in addr:
                        port_str = addr.rsplit(":", 1)[-1]
                        try:
                            port = int(port_str)
                            users = parts[-1] if "pid=" in parts[-1] else ""
                            if "pid=" in users:
                                pid_str = users.split("pid=")[1].split(",")[0]
                                ports[port] = int(pid_str)
                        except ValueError:
                            pass
        except FileNotFoundError:
            pass
        return ports

    def get_process_cwd(self, pid: int) -> Path | None:
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
            return Path(cwd)
        except (OSError, FileNotFoundError):
            return None

    def get_process_name(self, pid: int) -> str | None:
        try:
            with open(f"/proc/{pid}/comm", "r") as f:
                return f.read().strip()
        except (OSError, FileNotFoundError):
            return None

    def get_process_cmdline(self, pid: int) -> str | None:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                # Arguments are null-separated
                cmdline = f.read().decode("utf-8", errors="ignore")
                return cmdline.replace("\x00", " ").strip()
        except (OSError, FileNotFoundError):
            return None

    def get_parent_pid(self, pid: int) -> int | None:
        try:
            with open(f"/proc/{pid}/stat", "r") as f:
                # Format: pid (comm) state ppid ...
                stat = f.read()
                # Find closing paren to skip comm which may contain spaces
                close_paren = stat.rfind(")")
                fields = stat[close_paren + 2 :].split()
                return int(
                    fields[1]
                )  # ppid is 4th field, but after (comm) it's index 1
        except (OSError, FileNotFoundError, IndexError, ValueError):
            return None


class MacOSAdapter(PlatformAdapter):
    """macOS implementation using lsof and ps.

    Each question is asked once for the whole machine and answered from that
    reading, because starting lsof or ps per port and per ancestor took up to a
    minute on a busy Mac. An adapter is therefore a snapshot: make a new one to
    see changes.
    """

    def get_listening_ports(self) -> dict[int, int]:
        return dict(self._listening_ports)

    def get_process_cwd(self, pid: int) -> Path | None:
        return self._cwds.get(pid)

    def get_process_name(self, pid: int) -> str | None:
        return self._parents_and_names.get(pid, (None, None))[1]

    def get_process_cmdline(self, pid: int) -> str | None:
        return self._cmdlines.get(pid)

    def get_parent_pid(self, pid: int) -> int | None:
        return self._parents_and_names.get(pid, (None, None))[0]

    @cached_property
    def _listening_ports(self) -> dict[int, int]:
        ports = {}
        for pid, addr in self._lsof_names("-iTCP", "-sTCP:LISTEN", "-nP"):
            try:
                ports[int(addr.rsplit(":", 1)[-1])] = pid
            except ValueError:
                pass
        return ports

    @cached_property
    def _cwds(self) -> dict[int, Path]:
        return {pid: Path(name) for pid, name in self._lsof_names("-d", "cwd")}

    @cached_property
    def _parents_and_names(self) -> dict[int, tuple[int, str | None]]:
        processes = {}
        for line in self._read_lines("ps", "-axww", "-o", "pid=,ppid=,comm="):
            pid, ppid, *name = line.split(None, 2)
            processes[int(pid)] = (int(ppid), name[0].strip() if name else None)
        return processes

    @cached_property
    def _cmdlines(self) -> dict[int, str]:
        # Its own ps call: names and arguments both hold spaces, so one line
        # carrying both could not be split apart.
        cmdlines = {}
        for line in self._read_lines("ps", "-axww", "-o", "pid=,args="):
            pid, *args = line.split(None, 1)
            if args:
                cmdlines[int(pid)] = args[0].strip()
        return cmdlines

    def _lsof_names(self, *selection: str) -> Iterator[tuple[int, str]]:
        """Yield (pid, name) for every file lsof selects."""
        pid = None
        for line in self._read_lines("lsof", *selection, "-Fpn"):
            if line.startswith("p"):
                pid = int(line[1:])
            elif line.startswith("n") and pid is not None:
                yield pid, line[1:]

    @staticmethod
    def _read_lines(*command: str) -> list[str]:
        try:
            # errors="replace": this reads every process on the machine, and one
            # with undecodable arguments must not fail the whole reading.
            result = subprocess.run(
                command, capture_output=True, text=True, errors="replace"
            )
        except FileNotFoundError:
            return []
        # Not splitlines(), which would also break a line at characters such as
        # U+2028 inside an argument.
        return [line for line in result.stdout.split("\n") if line.strip()]


def get_adapter() -> PlatformAdapter:
    """Factory: return the appropriate adapter for this platform."""
    system = platform.system()
    if system == "Linux":
        return LinuxAdapter()
    elif system == "Darwin":
        return MacOSAdapter()
    raise RuntimeError(f"Unsupported platform: {system}")


# --- Core Logic (testable with mock adapter) ---


class ServerFinder:
    """Find and inspect servers by port. Accepts adapter for testability."""

    def __init__(self, adapter: PlatformAdapter):
        self.adapter = adapter

    def _find_best_directory(self, pid: int) -> Path | None:
        """Walk up process tree to find first meaningful (non-root) directory."""
        current_pid = pid
        for _ in range(10):  # Max depth to prevent infinite loops
            cwd = self.adapter.get_process_cwd(current_pid)
            if cwd and str(cwd) != "/":
                return cwd
            ppid = self.adapter.get_parent_pid(current_pid)
            if not ppid or ppid == current_pid or ppid <= 1:
                break
            current_pid = ppid
        # Fall back to original process cwd even if it's /
        return self.adapter.get_process_cwd(pid)

    def find_servers(self, exclude_ports: set[int] | None = None) -> list[dict]:
        """Find all listening servers with their ports, directories, and process info."""
        exclude_ports = exclude_ports or set()
        servers = []
        ports = self.adapter.get_listening_ports()

        for port, pid in ports.items():
            if port in exclude_ports:
                continue
            cwd = self._find_best_directory(pid)
            name = self.adapter.get_process_name(pid)
            cmdline = self.adapter.get_process_cmdline(pid)
            tree = self.adapter.get_process_tree(pid)
            servers.append(
                {
                    "port": port,
                    "pid": pid,
                    "process": name or "unknown",
                    "cmdline": cmdline or "unknown",
                    "directory": str(cwd) if cwd else "unknown",
                    "tree": tree,
                }
            )

        return sorted(servers, key=lambda s: s["port"])

    def find_for_directory(self, directory: Path) -> list[dict]:
        """Find all servers running in a specific directory."""
        directory = directory.resolve()
        matches = []
        for server in self.find_servers():
            if server["directory"] != "unknown":
                if Path(server["directory"]).resolve() == directory:
                    matches.append(server)
        return matches

    def find_by_port(self, port: int) -> dict | None:
        """Find server on a specific port."""
        for server in self.find_servers():
            if server["port"] == port:
                return server
        return None

    def find_available_port(
        self,
        start: int = 4000,
        end: int = 4010,
        exclude: set[int] | None = None,
    ) -> int | None:
        """Find an available port in the given range.

        `exclude` lets callers reserve ports they have already chosen in the
        same pass (e.g. an HTTP port picked just before the livereload port)
        even though nothing is listening on them yet.
        """
        ports_in_use = set(self.adapter.get_listening_ports().keys())
        if exclude:
            ports_in_use |= exclude
        for port in range(start, end + 1):
            if port not in ports_in_use:
                return port
        return None

    def plan_run(
        self,
        directory: Path,
        process: str | None = None,
        http: int = 4000,
        livereload: int | None = None,
        span: int = 20,
    ) -> dict:
        """Decide whether a server may be launched in `directory`.

        This is the pure decision behind the `run` command, kept separate so it
        can be unit-tested with a mock adapter. It never starts anything.

        Returns either:
          {"conflict": [server, ...]}   -- a matching server already serves the
                                           directory; do NOT start a second one.
          {"conflict": [], "http": int, "livereload": int | None,
           "http_requested": int, "http_owner": str | None,
           "livereload_requested": int | None, "livereload_owner": str | None}
        """
        directory = Path(directory).resolve()
        existing = self.find_for_directory(directory)
        if process:
            needle = process.lower()
            existing = [
                s
                for s in existing
                if needle in s["process"].lower() or needle in s["cmdline"].lower()
            ]

        # One server can hold several ports (jekyll: http + livereload); dedupe
        # by pid so the conflict message names one process, not two rows.
        seen: set[int] = set()
        conflict: list[dict] = []
        for s in existing:
            if s["pid"] not in seen:
                seen.add(s["pid"])
                conflict.append(s)
        if conflict:
            return {"conflict": conflict}

        chosen_http = self.find_available_port(http, http + span)
        http_owner = None
        if chosen_http != http:
            owner = self.find_by_port(http)
            http_owner = owner["directory"] if owner else None

        chosen_lr = None
        lr_owner = None
        if livereload is not None:
            reserve = {chosen_http} if chosen_http is not None else None
            chosen_lr = self.find_available_port(
                livereload, livereload + span, exclude=reserve
            )
            if chosen_lr != livereload:
                owner = self.find_by_port(livereload)
                lr_owner = owner["directory"] if owner else None

        return {
            "conflict": [],
            "http": chosen_http,
            "livereload": chosen_lr,
            "http_requested": http,
            "http_owner": http_owner,
            "livereload_requested": livereload,
            "livereload_owner": lr_owner,
        }


# --- Utilities ---


def get_tailscale_hostname() -> str | None:
    """Get the Tailscale hostname for this machine."""
    try:
        result = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            data = json.loads(result.stdout)
            hostname = data.get("Self", {}).get("DNSName", "")
            return hostname.rstrip(".")
    except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
        pass
    return None


def get_url(port: int, hostname: str | None = None) -> str:
    """Build URL for a port, using Tailscale hostname if available."""
    host = hostname or "localhost"
    return f"http://{host}:{port}"


def substitute_ports(tokens: list[str], http: int, livereload: int | None) -> list[str]:
    """Replace {http}/{port}/{livereload} placeholders in a command's argv."""
    out = []
    for t in tokens:
        t = t.replace("{http}", str(http)).replace("{port}", str(http))
        if livereload is not None:
            t = t.replace("{livereload}", str(livereload))
        out.append(t)
    return out


def _same_directory(dir_str: str, directory: Path) -> bool:
    """True if a server's directory string refers to the same path as `directory`.

    "unknown" counts as NOT the same: a port held by a process whose cwd we
    can't read is still worth surfacing as a conflict rather than hiding.
    """
    if not dir_str or dir_str == "unknown":
        return False
    try:
        return Path(dir_str).resolve() == directory.resolve()
    except (OSError, ValueError):
        return False


# --- CLI Commands ---


def get_finder() -> ServerFinder:
    """Get a finder with the appropriate platform adapter."""
    return ServerFinder(get_adapter())


@app.command()
def status(
    port_range: str = typer.Option(
        None, "--range", "-r", help="Port range to show (e.g., 4000-4010)"
    ),
    full: bool = typer.Option(
        False, "--full", "-f", help="Show full output without truncation"
    ),
    output_json: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
    process_filter: str = typer.Option(
        None, "--process", "-p", help="Filter by process name (e.g., bundle, node)"
    ),
):
    """Show all running servers."""
    hostname = get_tailscale_hostname()
    finder = get_finder()
    servers = finder.find_servers()

    # Filter by port range if specified
    if port_range:
        try:
            start, end = map(int, port_range.split("-"))
            servers = [s for s in servers if start <= s["port"] <= end]
        except ValueError:
            console.print(f"[red]Invalid range format: {port_range}[/red]")
            return

    # Filter by process name
    if process_filter:
        servers = [
            s
            for s in servers
            if process_filter.lower() in s["process"].lower()
            or process_filter.lower() in s["cmdline"].lower()
        ]

    if not servers:
        if output_json:
            print("[]")
        else:
            console.print("[dim]No servers running.[/dim]")
        return

    # Add URL to each server
    for s in servers:
        s["url"] = get_url(s["port"], hostname)

    if output_json:
        print(json.dumps(servers, indent=2))
    elif full:
        # Plain text output for agents/scripts
        for s in servers:
            console.print(f":{s['port']} (pid {s['pid']})")
            console.print(f"  dir: {s['directory']}")
            console.print(f"  url: {s['url']}")
            console.print("  tree:")
            # Show process tree with vertical lines (reversed = root first)
            tree = list(reversed(s["tree"]))
            for i, p in enumerate(tree):
                if i == 0:
                    console.print(f"    [{p['pid']}] {p['cmdline']}")
                else:
                    indent = "    " + "    " * (i - 1)
                    console.print(f"{indent}└─ [{p['pid']}] {p['cmdline']}")
            console.print()
    else:
        # Compact output
        for s in servers:
            console.print(
                f"[cyan]:{s['port']}[/cyan] [yellow]{s['process']}[/yellow] [dim]→[/dim] [blue]{s['url']}[/blue]"
            )
        console.print()
        console.print("[dim]Run with --full or --json for more details[/dim]")


@app.command()
def check(
    directory: Path = typer.Argument(None, help="Directory to check (default: cwd)"),
    expected_port: int | None = typer.Option(
        None,
        "--port",
        "-p",
        help="Only succeed if a server is listening on this port in the directory",
    ),
    expected_process: str | None = typer.Option(
        None,
        "--process",
        help="Only succeed if a server's process name or cmdline matches (substring, case-insensitive)",
    ),
):
    """Check what servers are running for a directory.

    Exits 0 when matching servers are found, 1 otherwise. Use --port or
    --process to require a specific server (e.g. `check . --port 4000` to
    confirm Jekyll is up before taking screenshots). Without filters,
    succeeds when any server has its cwd in the directory.
    """
    directory = directory or Path.cwd()
    hostname = get_tailscale_hostname()
    finder = get_finder()
    servers = finder.find_for_directory(directory)

    # Apply filters so callers can ask for a specific server rather than
    # "any dev server in this cwd" (see issue #60).
    if expected_port is not None:
        servers = [s for s in servers if s["port"] == expected_port]
    if expected_process is not None:
        needle = expected_process.lower()
        servers = [
            s
            for s in servers
            if needle in s["process"].lower() or needle in s["cmdline"].lower()
        ]

    if servers:
        console.print(f"[green]✓[/green] Servers running for [cyan]{directory}[/cyan]")
        for s in servers:
            url = get_url(s["port"], hostname)
            console.print(
                f"  :{s['port']} [yellow]{s['process']}[/yellow] "
                f"[dim]({s['cmdline']})[/dim] → [blue]{url}[/blue]"
            )
        return

    # No match — explain why and exit non-zero so shell callers can branch.
    if expected_port is not None or expected_process is not None:
        criteria_parts = []
        if expected_port is not None:
            criteria_parts.append(f"port {expected_port}")
        if expected_process is not None:
            criteria_parts.append(f"process matching '{expected_process}'")
        criteria = " and ".join(criteria_parts)
        console.print(
            f"[yellow]✗[/yellow] No server with {criteria} in [cyan]{directory}[/cyan]"
        )
        # The most useful diagnostic: the requested port may be held by a
        # server in a DIFFERENT directory. That's why a new server can't bind
        # and why curl on the port returns another checkout's stale content.
        # Directory-scoped output alone hides this, so report it explicitly.
        if expected_port is not None:
            holder = finder.find_by_port(expected_port)
            if holder and not _same_directory(holder["directory"], directory):
                where = (
                    f"a server in [cyan]{holder['directory']}[/cyan]"
                    if holder["directory"] != "unknown"
                    else "another process (directory unknown)"
                )
                console.print(
                    f"[red]  ⚠ Port conflict:[/red] port {expected_port} is already "
                    f"in use by {where} (pid {holder['pid']}): [dim]{holder['cmdline']}[/dim]"
                )
                console.print(
                    "[dim]    A new server can't bind here — stop that one or "
                    "use a different port.[/dim]"
                )
        # Still show what is running in the dir so the caller can see the
        # stray processes that confused them.
        other = finder.find_for_directory(directory)
        if other:
            console.print("[dim]  Other servers in this directory:[/dim]")
            for s in other:
                console.print(
                    f"[dim]    :{s['port']} {s['process']} ({s['cmdline']})[/dim]"
                )
    else:
        console.print(f"[yellow]✗[/yellow] No servers for [cyan]{directory}[/cyan]")
        available = finder.find_available_port()
        if available:
            console.print(f"  Available port: [cyan]{available}[/cyan]")

    raise typer.Exit(code=1)


@app.command()
def port(port: int = typer.Argument(..., help="Port to check")):
    """Check what's running on a specific port."""
    hostname = get_tailscale_hostname()
    finder = get_finder()
    server = finder.find_by_port(port)

    if server:
        url = get_url(port, hostname)
        console.print(
            f"[green]✓[/green] Port [cyan]{port}[/cyan] in use (pid {server['pid']})"
        )
        console.print(f"  cmd: {server['cmdline']}")
        console.print(f"  dir: [green]{server['directory']}[/green]")
        console.print(f"  url: [blue]{url}[/blue]")
    else:
        console.print(f"[dim]Port {port} is available[/dim]")


@app.command()
def suggest(
    start: int = typer.Option(4000, "--start", "-s", help="Start of port range"),
    end: int = typer.Option(4010, "--end", "-e", help="End of port range"),
):
    """Find an available port in a range."""
    hostname = get_tailscale_hostname()
    finder = get_finder()
    available = finder.find_available_port(start, end)

    if available:
        url = get_url(available, hostname)
        console.print(f"[bold]{available}[/bold]")
        console.print(f"[dim]URL: {url}[/dim]")
    else:
        console.print(f"[red]No available ports in range {start}-{end}[/red]")


@app.command()
def version():
    """Print the running-servers version (for capability gating in scripts)."""
    # Plain print (not console) so callers can parse it without rich markup.
    print(__version__)


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def run(
    command: list[str] = typer.Argument(
        None,
        help="Command to launch, after `--`. {http}/{livereload} are substituted.",
    ),
    directory: Path = typer.Option(
        None, "--dir", "-d", help="Directory to guard on (default: cwd)"
    ),
    process: str = typer.Option(
        None,
        "--process",
        "-p",
        help="Only a server whose process/cmdline matches counts as 'already here'",
    ),
    http: int = typer.Option(4000, "--http", help="Preferred HTTP port"),
    livereload: int = typer.Option(
        None, "--livereload", "-l", help="Preferred livereload port (optional)"
    ),
    span: int = typer.Option(
        20, "--span", help="How many ports above the preferred to search for a free one"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the resolved command instead of executing it"
    ),
):
    """Launch a dev server, but only if one isn't already serving this directory.

    Fails (exit 1) if a --process-matching server already serves the directory.
    Otherwise picks a free HTTP port (preferring --http) plus a free livereload
    port, substitutes {http}/{livereload} into the command, and execs it so the
    server's stdout, Ctrl+C, and exit code pass straight through.
    """
    directory = (directory or Path.cwd()).resolve()
    hostname = get_tailscale_hostname()
    finder = get_finder()
    plan = finder.plan_run(
        directory, process=process, http=http, livereload=livereload, span=span
    )

    if plan["conflict"]:
        s = plan["conflict"][0]
        url = get_url(s["port"], hostname)
        label = process or s["process"]
        err_console.print(
            f"[red]✗[/red] {label} already running here on [cyan]:{s['port']}[/cyan] "
            f"(pid {s['pid']}) [dim]→[/dim] [blue]{url}[/blue]"
        )
        err_console.print(f"[dim]  {directory}[/dim]")
        raise typer.Exit(code=1)

    chosen_http = plan["http"]
    chosen_lr = plan["livereload"]
    if chosen_http is None:
        err_console.print(f"[red]✗[/red] No free port in {http}-{http + span}")
        raise typer.Exit(code=1)
    if livereload is not None and chosen_lr is None:
        err_console.print(
            f"[red]✗[/red] No free livereload port in {livereload}-{livereload + span}"
        )
        raise typer.Exit(code=1)

    # Drift notes go to stderr so stdout stays the server's (or, in --dry-run,
    # the resolved command line only).
    if chosen_http != http:
        owner = plan["http_owner"] or "another process"
        err_console.print(
            f"[dim]ℹ port {http} held by {owner} — using :{chosen_http}[/dim]"
        )
    if livereload is not None and chosen_lr != livereload:
        owner = plan["livereload_owner"] or "another process"
        err_console.print(
            f"[dim]ℹ livereload {livereload} held by {owner} — using :{chosen_lr}[/dim]"
        )

    resolved = substitute_ports(list(command or []), chosen_http, chosen_lr)
    if not resolved:
        err_console.print("[red]✗[/red] No command given (expected: run … -- CMD)")
        raise typer.Exit(code=2)
    leftovers = [t for t in resolved if "{livereload}" in t]
    if leftovers:
        err_console.print(
            "[red]✗[/red] Command uses {livereload} but no --livereload port was given"
        )
        raise typer.Exit(code=2)

    url = get_url(chosen_http, hostname)
    err_console.print(f"🔨 serving [cyan]{directory}[/cyan] on :{chosen_http} → {url}")

    if dry_run:
        print(" ".join(resolved))
        raise typer.Exit(code=0)

    os.execvp(resolved[0], resolved)


if __name__ == "__main__":
    app()
