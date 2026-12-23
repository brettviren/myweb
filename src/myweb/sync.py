"""Syncing the ~/keep datasets with peers: other hosts that have a copy.

~/keep is a datalad superdataset, git-annex repositories all.  Each peer is
a host with its own copy, reached over ssh (any git URL will do), and this
host and its peers exchange in both directions, so work started or edited
on any of them reaches the rest.  What is exchanged, per dataset, is what
``git annex sync --content`` does:

- local changes are first saved (committed, new files annexed per the
  dataset's .gitattributes), as ``datalad save`` does;
- the peer's branch is merged into ours, and the git-annex branches too;
- ours is pushed to the peer's ``synced/<branch>``, which the peer merges
  at its next sync, so the peer's checked out files are never pulled from
  under it;
- annexed file content missing at either end is copied.

Subdatasets go first and the superdataset last, so the superdataset's
pointers to its subdatasets agree on both ends and then merge cleanly.  A
pointer that both ends moved still conflicts when neither end's commit
contains the other's; if the subdataset as merged here contains both, that
is what the superdataset records.  Other conflicts are undone and
described, with how to fix them, unless told to take a side.

Peers come from ``[sync.peer.<name>]`` of the configuration, or are given
as a URL on the command line.  See ``settings`` for what can be set.
"""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from . import vcs
from .config import Config, ConfigError, expand, xdg_dir

CONFLICT_POLICIES = ("abort", "ours", "theirs")
DIRECTIONS = ("both", "pull", "push")
ROOT = "."
#: ssh must never wait for a person in an unattended job or on a dead host.
SSH = "ssh -o ConnectTimeout=20"
#: git-annex's progress and git's chatter, of no use when reporting an error.
NOISE = re.compile(r"^(\s*$|Counting|Compressing|Writing|Enumerating|Delta|remote: (Counting|Compressing|Total)|Total )")


class SyncError(Exception):
    pass


@dataclass
class Peer:
    name: str
    #: Where its ~/keep is: any git URL, eg "haiku:keep" or "ssh://haiku/home/bv/keep".
    url: str
    #: Exchange annexed content too, else the setting for all.
    content: bool | None = None
    #: Only these datasets, else all.
    datasets: list[str] = field(default_factory=list)
    #: Its git-annex-shell, if ssh does not find it: eg "~/.local/bin/git-annex-shell".
    annex_shell: str = ""

    def dataset_url(self, rel: str) -> str:
        url = self.url.rstrip("/")
        return url if rel == ROOT else f"{url}/{rel}"


@dataclass
class Settings:
    root: Path = field(default_factory=lambda: expand("~/keep"))
    #: The name this host goes by among peers, which are never synced with.
    me: str = ""
    content: bool = True
    save: bool = True
    on_conflict: str = "abort"
    #: Only these datasets, else all.
    datasets: list[str] = field(default_factory=list)
    peers: dict[str, Peer] = field(default_factory=dict)


@dataclass
class Options:
    """What one run of sync does, from the command line over the settings."""

    content: bool | None = None
    save: bool | None = None
    on_conflict: str | None = None
    datasets: list[str] = field(default_factory=list)
    direction: str = "both"
    clone: bool = False
    dry_run: bool = False


@dataclass
class Conflict:
    path: str
    #: What conflicted and why, eg "both changed it".
    what: str
    #: How to fix it, shell commands or advice, one per line.
    fix: list[str] = field(default_factory=list)


@dataclass
class Result:
    dataset: str  # relative path, "." for the superdataset, "" for the peer itself
    saved: bool = False
    pulled: int = 0
    #: Files whose merge conflicted, and the merge was undone (or took a side).
    conflicts: list[str] = field(default_factory=list)
    #: What each of conflicts is and how to fix it.
    details: list[Conflict] = field(default_factory=list)
    #: How to fix the conflicts as a whole.
    fix: list[str] = field(default_factory=list)
    resolved: bool = False
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not (self.error or (self.conflicts and not self.resolved))


def _bool(val, what: str) -> bool:
    if not isinstance(val, bool):
        raise ConfigError(f"{what} must be true or false")
    return val


def _names(val, what: str) -> list[str]:
    if isinstance(val, str) or not isinstance(val, list) or not all(isinstance(v, str) for v in val):
        raise ConfigError(f"{what} must be a list of dataset paths")
    return val


def check_policy(policy: str) -> str:
    if policy not in CONFLICT_POLICIES:
        raise ConfigError(f"on_conflict must be one of {', '.join(CONFLICT_POLICIES)}")
    return policy


def settings(cfg: Config) -> Settings:
    """The [sync] of the configuration::

        [sync]
        root = "~/keep"          # the superdataset
        self = "hokum"           # what peers call this host, default its host name
        content = true           # exchange annexed content, not just history
        save = true              # first save local changes
        on_conflict = "abort"    # or "ours" or "theirs", for a merge that conflicts
        datasets = []            # only these, eg ["talks"], default all

        [sync.peer.haiku]
        url = "haiku:keep"       # its copy of root
        content = false          # these override the above
        datasets = ["talks", "."]
        annex_shell = "~/.local/bin/git-annex-shell"
    """
    raw = cfg.sync
    st = Settings(me=str(raw.get("self") or cfg.host))
    if "root" in raw:
        st.root = expand(raw["root"])
    if "content" in raw:
        st.content = _bool(raw["content"], "[sync] content")
    if "save" in raw:
        st.save = _bool(raw["save"], "[sync] save")
    if "on_conflict" in raw:
        st.on_conflict = check_policy(raw["on_conflict"])
    if "datasets" in raw:
        st.datasets = _names(raw["datasets"], "[sync] datasets")
    for name, conf in (raw.get("peer") or {}).items():
        if not isinstance(conf, dict) or not str(conf.get("url", "")).strip():
            raise ConfigError(f"[sync.peer.{name}] needs a url")
        peer = Peer(name, _url(str(conf["url"])))
        if "content" in conf:
            peer.content = _bool(conf["content"], f"[sync.peer.{name}] content")
        if "datasets" in conf:
            peer.datasets = _names(conf["datasets"], f"[sync.peer.{name}] datasets")
        peer.annex_shell = str(conf.get("annex_shell", ""))
        st.peers[name] = peer
    return st


def _url(url: str) -> str:
    """URL, with a leading ~ of a local path expanded, which git does not."""
    return str(expand(url)) if url.startswith(("~", "/", ".")) else url


def is_url(spec: str) -> bool:
    """Whether SPEC, a peer on the command line, is a place and not a name."""
    return any(c in spec for c in ":/~") or spec.startswith(".")


def peer_name(url: str) -> str:
    """A remote name for URL: its host, or for a path the path."""
    m = re.match(r"^(?:[a-z+]+://)?(?:[^@/:]+@)?([^:/]+)[:/]", url)
    if m and not url.startswith(("/", ".", "~")):
        return re.sub(r"[^A-Za-z0-9_-]+", "-", m[1])
    return "path-" + re.sub(r"[^A-Za-z0-9_-]+", "-", str(Path(url).resolve()).strip("/"))


def choose_peers(st: Settings, specs: list[str]) -> list[Peer]:
    """The peers to sync with: those named (a name of a configured peer,
    else a URL), else all the configured but this host, so one config can
    list every host's peers.  Naming this host is an error."""
    if not specs:
        others = [p for p in st.peers.values() if p.name != st.me]
        if not others:
            raise ConfigError("no peers: give a URL such as haiku:keep, or configure [sync.peer.<name>] url = ..."
                              + (f" ({st.me} is this host)" if st.me in st.peers else ""))
        return others
    out = []
    for spec in specs:
        if spec in st.peers:
            peer = st.peers[spec]
        elif is_url(spec):
            url = _url(spec)
            peer = Peer(peer_name(url), url)
        else:
            raise ConfigError(f"unknown peer {spec!r}, configured: {', '.join(st.peers) or 'none'}; or give a URL")
        if st.me and peer.name == st.me:
            raise ConfigError(f"peer {peer.name} is this host")
        out.append(peer)
    return out


# Running git.


#: git configuration for every git sync runs.  A subdataset's commit-graph
#: makes git (2.47 at least) fail to read the subdataset's commits when it
#: merges the superdataset's pointer to it ("Could not read <commit>"), so a
#: pointer it could fast-forward conflicts instead.
GIT_CONFIG = {"core.commitGraph": "false"}


def environment() -> dict:
    """The environment for git: ssh that does not prompt unless a person is
    there, and GIT_CONFIG, which reaches the git that git-annex runs too."""
    env = dict(os.environ)
    if "GIT_SSH" not in env and "GIT_SSH_COMMAND" not in env:
        env["GIT_SSH_COMMAND"] = SSH if sys.stdin.isatty() else SSH + " -o BatchMode=yes"
    count = int(env.get("GIT_CONFIG_COUNT") or 0)
    for key, val in GIT_CONFIG.items():
        env[f"GIT_CONFIG_KEY_{count}"], env[f"GIT_CONFIG_VALUE_{count}"] = key, val
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env


def run(args: list[str], cwd: Path, timeout: float | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, cwd=cwd, env=environment(), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SyncError(f"{' '.join(args[:3])} timed out after {timeout:.0f} s") from None
    except OSError as err:
        raise SyncError(f"cannot run {args[0]}: {err}") from None


def tail(proc: subprocess.CompletedProcess, lines: int = 6) -> str:
    """The last of what PROC said that tells what went wrong."""
    text = [l.strip() for l in (proc.stdout + "\n" + proc.stderr).splitlines() if not NOISE.match(l)]
    return "; ".join(text[-lines:]) or f"exit {proc.returncode}"


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = run(["git", *args], repo)
    if check and proc.returncode:
        raise SyncError(f"git {args[0]} in {repo}: {tail(proc)}")
    return proc.stdout.strip()


def branch(repo: Path) -> str:
    return git(repo, "symbolic-ref", "-q", "--short", "HEAD", check=False)


def dirty(repo: Path) -> bool:
    return bool(git(repo, "status", "--porcelain"))


def merging(repo: Path) -> bool:
    return run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], repo).returncode == 0


# The datasets.


def subdatasets(repo: Path) -> list[str]:
    """The paths of the subdatasets REPO declares, relative to it."""
    if not (repo / ".gitmodules").exists():
        return []
    out = git(repo, "config", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.path$", check=False)
    return [line.split(None, 1)[1] for line in out.splitlines() if " " in line]


def installed(path: Path) -> bool:
    return (path / ".git").exists()


def datasets(root: Path) -> list[tuple[str, bool]]:
    """Every dataset under ROOT, as (path relative to it, installed here),
    the deepest first and ROOT itself last."""
    found: list[tuple[str, bool]] = []

    def walk(repo: Path, rel: str) -> None:
        if not installed(repo):
            found.append((rel, False))
            return
        for sub in subdatasets(repo):
            walk(repo / sub, f"{rel}/{sub}" if rel != ROOT else sub)
        found.append((rel, True))

    walk(root, ROOT)
    return sorted(found, key=lambda d: (d[0] == ROOT, -d[0].count("/"), d[0]))


def path_of(st: Settings, rel: str) -> Path:
    return st.root if rel == ROOT else st.root / rel


# Cloning what this host lacks.


def _local(url: str) -> list[str]:
    """git options letting it clone a submodule from a local path, which it
    refuses by default, as a peer given by one needs."""
    return ["-c", "protocol.file.allow=always"] if not re.match(r"^([a-z+]+://|[^/]*:)", url) else []


def _annex_init(repo: Path) -> None:
    proc = run(["git", "annex", "init"], repo)
    if proc.returncode:
        raise SyncError(f"git annex init in {repo}: {tail(proc)}")


def _on_branch(repo: Path, remote: str) -> None:
    """Put a freshly cloned submodule on its branch, from detached HEAD."""
    head = git(repo, "symbolic-ref", "-q", "--short", f"refs/remotes/{remote}/HEAD", check=False)
    name = head.split("/", 1)[1] if "/" in head else "master"
    git(repo, "checkout", "-q", "-B", name, "--track", f"{remote}/{name}")


def _restriction(st: Settings, peer: Peer, opts: Options) -> list[str]:
    """The datasets asked for, none if all."""
    return opts.datasets or peer.datasets or st.datasets


def clone(st: Settings, peer: Peer, opts: Options) -> list[str]:
    """Make this host's root and the wanted subdatasets it lacks from
    PEER's.  Return what was made."""
    made = []
    if not installed(st.root):
        st.root.parent.mkdir(parents=True, exist_ok=True)
        proc = run(["git", *_local(peer.url), "clone", "-o", peer.name, peer.url, str(st.root)], st.root.parent)
        if proc.returncode:
            raise SyncError(f"cannot clone {peer.url}: {tail(proc)}")
        _annex_init(st.root)
        made.append(ROOT)
    only = _restriction(st, peer, opts)

    def install(repo: Path, rel: str) -> None:
        for sub in subdatasets(repo):
            path = repo / sub
            full = f"{rel}/{sub}" if rel != ROOT else sub
            wanted = not only or any(w == full or w.startswith(full + "/") for w in only)
            if wanted and not installed(path):
                git(repo, *_local(peer.url), "submodule", "update", "--init", "--", sub)
                git(path, "remote", "rename", "origin", peer.name)
                _on_branch(path, peer.name)
                _annex_init(path)
                made.append(full)
            if installed(path):
                install(path, full)

    install(st.root, ROOT)
    return made


# Syncing.


def _selected(st: Settings, peer: Peer, opts: Options) -> list[str]:
    """The datasets to sync with PEER: all, less what the settings, the
    peer and the command line leave out, deepest first."""
    found = [rel for rel, _ in datasets(st.root)]
    wanted = _restriction(st, peer, opts)
    if not wanted:
        return found
    unknown = [w for w in wanted if w not in found]
    if unknown:
        raise ConfigError(f"no dataset {', '.join(unknown)} under {st.root}, it has: {', '.join(found)}")
    return [rel for rel in found if rel in wanted]


def ensure_remote(repo: Path, peer: Peer, rel: str) -> None:
    """Make REPO's remote of PEER's name point at PEER's copy of it."""
    url = peer.dataset_url(rel)
    have = git(repo, "config", "--get", f"remote.{peer.name}.url", check=False)
    if not have:
        git(repo, "remote", "add", peer.name, url)
    elif have != url:
        git(repo, "remote", "set-url", peer.name, url)
    if peer.annex_shell:
        git(repo, "config", f"remote.{peer.name}.annex-shell", str(expand(peer.annex_shell)))
    # An earlier failure to reach it must not keep annex off for good.
    git(repo, "config", "--unset", f"remote.{peer.name}.annex-ignore", check=False)


def _lacking(repo: Path, peer: Peer) -> bool:
    """Whether PEER has annexed content REPO lacks, as it now says it does."""
    run(["git", "fetch", "--quiet", peer.name], repo)
    proc = run(["git", "annex", "find", "--not", "--in", "here", "--in", peer.name], repo)
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _unmerged(repo: Path) -> list[str]:
    return git(repo, "diff", "--name-only", "--diff-filter=U").splitlines()


def _stages(repo: Path) -> dict[str, dict[int, tuple[str, str]]]:
    """The unmerged paths of REPO: {path: {stage: (mode, object)}}, stage 1
    the merge base, 2 ours, 3 theirs."""
    out: dict[str, dict[int, tuple[str, str]]] = {}
    for line in git(repo, "ls-files", "-u", "-z").split("\0"):
        if not line.strip():
            continue
        info, path = line.split("\t", 1)
        mode, obj, stage = info.split()
        out.setdefault(path, {})[int(stage)] = (mode, obj)
    return out


def _contains(repo: Path, commit: str, head: str = "HEAD") -> bool:
    """Whether REPO has COMMIT and HEAD contains it."""
    return run(["git", "merge-base", "--is-ancestor", commit, head], repo).returncode == 0


def _short(sha: str) -> str:
    return sha[:8]


GITLINK = "160000"


def _merge_pointers(repo: Path, stages: dict) -> list[str]:
    """Settle the conflicts over subdataset pointers of REPO that the
    subdataset here resolves: its HEAD contains both sides.  Return the
    paths settled."""
    done = []
    for path, sides in stages.items():
        modes = {mode for mode, _ in sides.values()}
        sub = repo / path
        if modes != {GITLINK} or 2 not in sides or 3 not in sides or not installed(sub):
            continue
        if all(_contains(sub, sides[i][1]) for i in (2, 3)):
            git(repo, "add", "--", path)
            done.append(path)
    return done


def _describe(st: Settings, peer: Peer, repo: Path, stages: dict) -> list[Conflict]:
    """What each conflict of the merge in progress in REPO is, and how to fix it."""
    out = []
    for path, sides in sorted(stages.items()):
        ours, theirs = sides.get(2), sides.get(3)
        if not (ours and theirs):
            gone = "here" if not ours else f"on {peer.name}"
            out.append(Conflict(path, f"deleted {gone}, changed on the other"))
            continue
        if ours[0] == GITLINK and theirs[0] == GITLINK:
            sub = repo / path
            rel = sub.relative_to(st.root).as_posix() if sub.is_relative_to(st.root) else str(sub)
            what = (f"subdataset {rel}: this host records {_short(ours[1])}, {peer.name} records "
                    f"{_short(theirs[1])}, and neither contains the other")
            if not installed(sub):
                fix = [f"install {rel} (myweb sync --clone {peer.name}), then sync again"]
            elif not _contains(sub, theirs[1]):
                fix = [f"sync {rel} first, it lacks {peer.name}'s {_short(theirs[1])}: "
                       f"myweb sync {peer.name} --dataset {rel}, then sync again"]
            else:
                # The subdataset is checked out at what lacks this host's own.
                fix = [f"merge this host's commit in {rel}: cd {sub} && git merge {_short(ours[1])}",
                       f"then: myweb sync {peer.name}"]
            out.append(Conflict(path, what, fix))
        else:
            out.append(Conflict(path, f"changed here and on {peer.name}"))
    return out


def _fix(st: Settings, peer: Peer, repo: Path, details: list[Conflict]) -> list[str]:
    """How to fix the file conflicts of DETAILS (the subdataset ones say their own)."""
    files = [c.path for c in details if not c.fix]
    if not files:
        return []
    name = branch(repo)
    return [
        f"keep one side of every conflict: myweb sync {peer.name} --on-conflict ours (this host's) "
        f"or theirs ({peer.name}'s)",
        f"or merge by hand: cd {repo} && git merge {peer.name}/{name}; edit "
        + ", ".join(files) + "; git add them; git commit; myweb sync " + peer.name,
    ]


def _take_side(repo: Path, peer: Peer, policy: str) -> str:
    """Merge PEER's branches into the branch with the conflicts going to
    POLICY's side.  Return the error, if any."""
    name = branch(repo)
    for ref in (f"refs/remotes/{peer.name}/{name}", f"refs/remotes/{peer.name}/synced/{name}"):
        if run(["git", "rev-parse", "-q", "--verify", ref], repo).returncode:
            continue
        if run(["git", "merge-base", "--is-ancestor", ref, "HEAD"], repo).returncode == 0:
            continue
        proc = run(["git", "merge", "--no-edit", "-X", policy, ref], repo)
        if proc.returncode:
            if merging(repo):
                git(repo, "merge", "--abort", check=False)
            return f"merge of {ref} failed: {tail(proc)}"
    return ""


def sync_dataset(st: Settings, peer: Peer, rel: str, opts: Options) -> Result:
    """Sync one dataset with PEER."""
    res = Result(rel)
    repo = path_of(st, rel)
    if not installed(repo):
        res.notes.append("not installed here, skipped (myweb sync --clone makes it)")
        return res
    content = next(v for v in (opts.content, peer.content, st.content) if v is not None)
    save = next(v for v in (opts.save, st.save) if v is not None)
    policy = opts.on_conflict or st.on_conflict
    name = branch(repo)
    if not name:
        res.error = f"{repo} is on no branch, check one out (git checkout master)"
        return res
    if opts.dry_run:
        if save and dirty(repo):
            res.notes.append("would save its changes")
        res.notes.append(f"would sync {'with content' if content else 'history only'} via {peer.dataset_url(rel)}")
        return res
    if save and dirty(repo):
        try:
            vcs.save(repo, "myweb sync: save changes" if rel != ROOT else "myweb sync: record datasets")
        except vcs.VcsError as err:
            res.error = str(err)
            return res
        res.saved = True
    ensure_remote(repo, peer, rel)
    before = git(repo, "rev-parse", "HEAD")
    cmd = ["git", "annex", "sync", "--no-commit", "--content" if content else "--no-content", peer.name]
    if opts.direction == "pull":
        cmd.insert(3, "--no-push")
    elif opts.direction == "push":
        cmd.insert(3, "--no-pull")
    proc = run(cmd, repo)
    if content and not proc.returncode and opts.direction != "push" and _lacking(repo, peer):
        # A peer not met before has not recorded where its content is until
        # we have pushed to it, so what it has is only seen on a second look.
        proc = run(cmd, repo)
    if proc.returncode and merging(repo):
        stages = _stages(repo)
        settled = _merge_pointers(repo, stages)
        if settled and len(settled) == len(stages):
            git(repo, "commit", "--no-edit", "-q")
            res.notes.append("merged subdataset pointers of " + ", ".join(settled))
            proc = run(cmd, repo)  # to finish the merges and push the result
    if proc.returncode and merging(repo):
        stages = _stages(repo)
        res.conflicts = sorted(stages)
        res.details = _describe(st, peer, repo, stages)
        res.fix = _fix(st, peer, repo, res.details)
        git(repo, "merge", "--abort", check=False)
        if policy != "abort":
            res.error = _take_side(repo, peer, policy)
            res.resolved = not res.error
            if res.resolved:
                proc = run(cmd, repo)  # to push the result
    if proc.returncode and not res.error and not (res.conflicts and not res.resolved):
        res.error = tail(proc)
    after = git(repo, "rev-parse", "HEAD")
    if after != before:
        res.pulled = int(git(repo, "rev-list", "--count", f"{before}..{after}"))
    if content and git(repo, "config", "--get", f"remote.{peer.name}.annex-ignore", check=False) == "true":
        res.warnings.append(f"{peer.name} has no git-annex-shell that ssh finds, so no annexed content moved; "
                            "set annex_shell of the peer to where it is")
    return res


@contextmanager
def lock() -> Iterator[None]:
    """Only one sync at a time, eg a timer's and yours."""
    path = xdg_dir("state") / "sync.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as fp:
        try:
            fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SyncError("another myweb sync is running") from None
        yield


def sync(st: Settings, peers: list[Peer], opts: Options) -> Iterator[tuple[Peer, Result]]:
    """Sync with each of PEERS, yielding each dataset's Result as it is done,
    and for a peer that can not be used, a Result of dataset "" with the error."""
    if opts.on_conflict:
        check_policy(opts.on_conflict)
    if opts.direction not in DIRECTIONS:
        raise ConfigError(f"direction must be one of {', '.join(DIRECTIONS)}")
    for peer in peers:
        if opts.clone and not opts.dry_run:
            try:
                for rel in clone(st, peer, opts):
                    yield peer, Result(rel, notes=["cloned"])
            except SyncError as err:
                yield peer, Result("", error=str(err))
                continue
        if not installed(st.root):
            yield peer, Result("", error=f"no dataset at {st.root}; to clone {peer.url} there use --clone")
            continue
        try:
            reach = run(["git", "ls-remote", "--quiet", peer.url], st.root, timeout=90)
        except SyncError as err:
            yield peer, Result("", error=str(err))
            continue
        if reach.returncode:
            yield peer, Result("", error=f"cannot reach {peer.url}: {tail(reach)}")
            continue
        for rel in _selected(st, peer, opts):
            try:
                yield peer, sync_dataset(st, peer, rel, opts)
            except (SyncError, ConfigError) as err:
                yield peer, Result(rel, error=str(err))
