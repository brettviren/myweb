"""Arrange for "myweb deploy", or "myweb sync", to run unattended: systemd,
cron or git hook (not for sync).

Each method makes text from the running myweb's own command so the
installed job runs the same program.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import Config

MARK = "# myweb-managed"
#: What a sync job is called where a deploy job has its target's name.
SYNC = "@sync"


@dataclass
class Unit:
    path: Path
    text: str


def myweb_command() -> list[str]:
    exe = shutil.which("myweb")
    return [exe] if exe else [sys.executable, "-m", "myweb"]


def deploy_command(target: str) -> str:
    return shlex.join([*myweb_command(), "deploy", target])


def systemd(cfg: Config, target: str, when: str, unitdir: Path) -> list[Unit]:
    """A service, a timer and a path unit watching the site's branch head."""
    name = f"myweb-deploy-{target}"
    head = cfg.site / ".git" / "HEAD"
    ref = (cfg.site / ".git" / head.read_text().split(":", 1)[1].strip()
           if head.exists() and head.read_text().startswith("ref:") else head)
    service = f"""\
{MARK}
[Unit]
Description=Build and deploy the {target} web site from {cfg.site}

[Service]
Type=oneshot
WorkingDirectory={cfg.site}
# Unattended jobs need to find hugo (uvx), emacs and rsync as you do.
Environment=PATH={os.environ.get("PATH", "")}
ExecStart={deploy_command(target)}
"""
    timer = f"""\
{MARK}
[Unit]
Description=Periodically build the {target} web site

[Timer]
OnCalendar={when}
Persistent=true

[Install]
WantedBy=timers.target
"""
    path = f"""\
{MARK}
[Unit]
Description=Build the {target} web site when its git branch moves

[Path]
PathChanged={ref}
Unit={name}.service

[Install]
WantedBy=default.target
"""
    return [
        Unit(unitdir / f"{name}.service", service),
        Unit(unitdir / f"{name}.timer", timer),
        Unit(unitdir / f"{name}.path", path),
    ]


def cron_line(target: str, when: str) -> str:
    path = shlex.quote(os.environ.get("PATH", ""))
    return f"{when} PATH={path} {deploy_command(target)} >/dev/null 2>&1 {MARK} {target}"


def install_cron(line: str, target: str) -> str:
    """Replace any myweb line for TARGET in the user's crontab with LINE."""
    proc = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    old = proc.stdout if proc.returncode == 0 else ""
    keep = [l for l in old.splitlines() if not l.endswith(f"{MARK} {target}")]
    new = "\n".join([*keep, line]) + "\n"
    subprocess.run(["crontab", "-"], input=new, text=True, check=True)
    return new


def git_hooks(cfg: Config, target: str) -> list[Unit]:
    """Hooks that build after a commit, a merge (pull) or a push received."""
    hooks = cfg.site / ".git" / "hooks"
    body = f"""\
#!/bin/sh
{MARK}
# Build the {target} site in the background so git is not held up.
unset GIT_DIR GIT_WORK_TREE
cd {shlex.quote(str(cfg.site))} || exit 0
nohup flock -n .git/myweb-deploy.lock {deploy_command(target)} >> .git/myweb-deploy.log 2>&1 &
"""
    return [Unit(hooks / name, body) for name in ("post-commit", "post-merge", "post-receive")]


def sync_command() -> str:
    return shlex.join([*myweb_command(), "sync", "--quiet"])


def sync_systemd(cfg: Config, when: str, unitdir: Path) -> list[Unit]:
    """A service and a timer syncing with the configured peers.  The delay
    keeps the hosts of a mesh from all trying each other at once."""
    service = f"""\
{MARK}
[Unit]
Description=Sync {cfg.sync.get("root", "~/keep")} with its peers

[Service]
Type=oneshot
# Unattended jobs need to find git, git-annex and ssh as you do.  ssh must
# get in without asking: a key without a passphrase, or SSH_AUTH_SOCK here.
Environment=PATH={os.environ.get("PATH", "")}
ExecStart={sync_command()}
"""
    timer = f"""\
{MARK}
[Unit]
Description=Periodically sync with peers

[Timer]
OnCalendar={when}
RandomizedDelaySec=30min
Persistent=true

[Install]
WantedBy=timers.target
"""
    return [Unit(unitdir / "myweb-sync.service", service), Unit(unitdir / "myweb-sync.timer", timer)]


def sync_cron_line(when: str) -> str:
    path = shlex.quote(os.environ.get("PATH", ""))
    return f"{when} PATH={path} {sync_command()} >/dev/null 2>&1 {MARK} {SYNC}"


def write(units: list[Unit], force: bool = False) -> list[Path]:
    out = []
    for unit in units:
        if unit.path.exists() and MARK not in unit.path.read_text() and not force:
            raise FileExistsError(f"{unit.path} exists and is not managed by myweb")
        unit.path.parent.mkdir(parents=True, exist_ok=True)
        unit.path.write_text(unit.text)
        if unit.path.parent.name == "hooks":
            unit.path.chmod(0o755)
        out.append(unit.path)
    return out
