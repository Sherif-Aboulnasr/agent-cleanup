# Agent Cleanup

![An idle build and a merged worktree qualify for review. Local edits put a worktree on hold. Nothing is deleted.](docs/overview.svg)

Find old build folders and merged Git worktrees worth inspecting. A clean branch can still hold ignored files or the last reference to a commit. Agent Cleanup checks both and **never removes anything**.

## Try it

Use Python 3.10+ and Git 2.35+ on macOS or Linux. No packages, login or background service required.

```sh
python3 -B agent_cleanup.py .
python3 -B agent_cleanup.py ../app ../feature --days 14 --base main
python3 -B agent_cleanup.py ../feature --json
```

Pass the root of each trusted checkout explicitly. Each gets a number in argument order, so a report can be shared without including absolute paths, filenames inside the folders, branch names or commit IDs.

```text
#1 hold   worktree           -            -  main or unregistered checkout
#1 review node_modules     12d    443.0 MiB  ignored build output
#2 review worktree          9d      2.4 MiB  clean linked checkout merged into base
#3 hold   worktree           -            -  local edits, untracked or ignored files
```

## How to read the report

**Review** means the item passed a conservative set of checks. Before making any changes, confirm that no process or session needs it, inspect local files, and verify that anything valuable is backed up. The tool does not inspect processes, network shares or remote branch state.

**Hold** means the item is active, protected, outside the supported layout or could not be fully inspected. An unreadable checkout root causes exit 1. Invalid arguments cause exit 2. Individual holds are ordinary findings and do not fail the command.

| Item | Conditions for review |
| --- | --- |
| Linked worktree | Registered, unlocked, attached to a branch other than the base, tip merged into the local base, full history, clean status including ignored files, no hidden index flags, no submodules or recognized Git operation in progress, and no HEAD reflog commits missing from branches, tags and remote-tracking refs. |
| Build folder | A top-level `.build`, `.next`, `.turbo`, `node_modules` or `target` directory ignored by Git with no tracked files. Each folder is assessed independently, even in a checkout marked hold. |

By default the newest modification time must be at least seven days old. Worktrees include the HEAD reflog file's modification time. A rewritten reflog can postpone review. Links, special files, device changes, nested Git repositories with a `.git` entry, `.keep`, `.env` and `.env.*` files block review during traversal.

## Limits

- Run on trusted repositories only. The tool disables optional Git locks and the filesystem monitor. Git status can still invoke configured filters. This is a local diagnostic, not a sandbox.
- A timestamp cannot detect open editors or builds reading cached files. Concurrent changes may make a report stale. Never pipe the report into an automated deletion command.
- Sizes count logical file bytes. Hard links, sparse files and shared filesystem blocks can make actual reclaimed space very different.
- The checkout check expects a standard Git directory layout with a file-backed HEAD reflog. Set `--base` to the local branch you integrate into. The tool never updates refs.

## Test

```sh
python3 -B test_cleanup.py
```

Tests create isolated Git repositories beside the test file, with synthetic branches, ignored files, a locked worktree and an otherwise unreachable commit.
