"""Audit explicit Git checkouts. No removal mode or network operations."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import time

OUTPUTS = (".build", ".next", ".turbo", "node_modules", "target")
BUSY = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "REVERT_HEAD",
        "CHERRY_PICK_HEAD", "BISECT_LOG", "index.lock", "sequencer")
DAY = 86400


class Hold(Exception):
    """Evidence missing or worth keeping."""


def git(root, *args, absent=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_ALLOW_PROTOCOL="")
    p = subprocess.run(["git", "-c", "core.fsmonitor=false",
                        "-c", "core.untrackedCache=false", *args],
                       cwd=root, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    if absent and p.returncode == 1:
        return None
    if p.returncode:
        raise Hold("Git check unavailable")
    return p.stdout


def measure(path, device):
    """Count logical bytes. A link or mount anywhere in a candidate stops review."""
    newest = size = 0
    pending = [path]
    while pending:
        folder = pending.pop()
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_dev != device:
            raise Hold("link or filesystem boundary")
        newest = max(newest, info.st_mtime)
        with os.scandir(folder) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                newest = max(newest, info.st_mtime)
                if entry.name.lower() in (".git", ".keep", ".env") or entry.name.lower().startswith(".env."):
                    raise Hold("protected file or nested repository")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))
                elif stat.S_ISREG(info.st_mode) and info.st_dev == device:
                    size += info.st_size
                else:
                    raise Hold("link, special file or filesystem boundary")
    return newest, size


def inspect_tree(root, base, device):
    record = git(root, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    match = b"worktree " + os.fsencode(root)
    rows = [r.split(b"\0") for r in record[1:] if r.split(b"\0")[0] == match]
    if len(rows) != 1 or not stat.S_ISREG((root / ".git").lstat().st_mode):
        raise Hold("main or unregistered checkout")
    if any(token.startswith((b"locked", b"prunable", b"detached")) for token in rows[0]):
        raise Hold("locked, prunable or detached worktree")
    gitdir = Path(os.fsdecode(git(root, "rev-parse", "--absolute-git-dir").removesuffix(b"\n")))
    names = {p.name for p in gitdir.iterdir()}
    if names.intersection(BUSY):
        raise Hold("Git operation in progress")
    branch = git(root, "symbolic-ref", "HEAD").strip()
    ref = "refs/heads/" + base
    if branch == os.fsencode(ref):
        raise Hold("base branch")
    git(root, "check-ref-format", ref)
    if git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Hold("shallow history")
    if git(root, "merge-base", "--is-ancestor", "HEAD", ref, absent=True) is None:
        raise Hold("branch tip not merged")
    flags = git(root, "ls-files", "-v", "-s", "-z").split(b"\0")
    if any(f and (not f.startswith(b"H ") or f.startswith(b"H 160000")) for f in flags):
        raise Hold("hidden index flags, submodule or pending changes")
    if git(root, "status", "--porcelain=v1", "-z", "--ignored",
           "--untracked-files=normal", "--ignore-submodules=all"):
        raise Hold("local edits, untracked or ignored files")
    history = git(root, "reflog", "show", "--format=%H", "HEAD").splitlines()
    if not history:
        raise Hold("missing HEAD reflog")
    for start in range(0, len(history), 128):
        group = [h.decode("ascii") for h in history[start:start + 128]]
        if git(root, "rev-list", "--max-count=1", *group, "--not",
               "--branches", "--tags", "--remotes"):
            raise Hold("unreferenced commit in HEAD history")
    latest = max(root.stat().st_mtime, (gitdir / "logs" / "HEAD").stat().st_mtime)
    size = 0
    for entry in root.iterdir():
        info = entry.lstat()
        latest = max(latest, info.st_mtime)
        if entry.name == ".git":
            continue
        if entry.name.lower() in (".keep", ".env") or entry.name.lower().startswith(".env."):
            raise Hold("protected file")
        if stat.S_ISDIR(info.st_mode):
            stamp, amount = measure(entry, device)
            latest = max(latest, stamp)
            size += amount
        elif stat.S_ISREG(info.st_mode) and info.st_dev == device:
            size += info.st_size
        else:
            raise Hold("link or special file")
    return latest, size


def audit(root, days, base, now):
    if root.is_symlink():
        raise Hold("symlink checkout")
    root = root.resolve(strict=True)
    device = root.stat().st_dev
    if git(root, "rev-parse", "--show-toplevel") != os.fsencode(root) + b"\n":
        raise Hold("provide the checkout root")
    entries = {p.name for p in root.iterdir()}
    for name in ["worktree", *(x for x in OUTPUTS if x in entries)]:
        row = {"item": name, "decision": "hold"}
        try:
            if name == "worktree":
                stamp, size = inspect_tree(root, base, device)
                reason = "clean linked checkout merged into base"
            else:
                if git(root, "ls-files", "-z", "--", name):
                    raise Hold("tracked content")
                if git(root, "check-ignore", "-q", "--", name, absent=True) is None:
                    raise Hold("directory is not ignored")
                stamp, size = measure(root / name, device)
                reason = "ignored build output"
            age = int((now - stamp) // DAY)
            row.update(days=max(age, 0), bytes=size)
            if age < days:
                raise Hold("recent activity")
            row.update(decision="review", reason=reason)
        except Hold as exc:
            row.update(reason=str(exc))
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            row.update(reason="incomplete inspection")
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, nargs="+")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--base", default="main", help="Local integration branch")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be at least 1")
    result = []
    now = time.time()
    failed = False
    for number, root in enumerate(args.checkout, 1):
        try:
            rows = list(audit(root, args.days, args.base, now))
        except (Hold, OSError, RuntimeError, subprocess.TimeoutExpired):
            failed = True
            rows = [dict(item="checkout", decision="hold", reason="cannot inspect checkout root")]
        for row in rows:
            result.append(dict(checkout=number, **row))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for row in result:
            age = f"{row['days']}d" if "days" in row else "-"
            size = f"{row['bytes'] / 1048576:.1f} MiB" if "bytes" in row else "-"
            print(f"#{row['checkout']} {row['decision']:6} {row['item']:14} {age:>5} {size:>12}  {row['reason']}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
