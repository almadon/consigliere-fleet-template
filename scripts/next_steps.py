"""What a setup script says when it has changed files: where they are, and the exact commands to ship them.

Nothing here (and no script that uses it) commits or pushes. A push to main deploys, so changes go through a branch and a pull request.

  since(): for a script that took snapshot() when it started. It lists what THIS run changed.
  text():  for named files or folders.
"""
import hashlib
import os
import shlex
import subprocess


def git(root, *args):
    try:
        p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.rstrip("\n") if p.returncode == 0 else ""


def changed_files(root, paths=()):
    """Files git sees as changed, new or deleted, optionally only under paths (relative to root)."""
    out = git(root, "-c", "core.quotepath=off", "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", "--", *paths)
    return [entry[3:] for entry in out.split("\0") if len(entry) > 3]


def snapshot(root):
    """{file: content hash} of everything uncommitted now (None for a deleted file)."""
    out = {}
    for rel in changed_files(root):
        try:
            with open(os.path.join(root, rel), "rb") as fh:
                out[rel] = hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            out[rel] = None
    return out


def _render(root, files, message, new_branch, notes=(), before_steps=(), after=()):
    branch = git(root, "branch", "--show-current")
    remotes = git(root, "remote").split()
    tracked = git(root, "config", "branch.main.remote")
    remote = tracked if tracked in remotes else ("origin" if "origin" in remotes else (remotes[0] if remotes else "origin"))
    on_main = branch in ("", "main", "master")
    target = new_branch if on_main else branch
    q = shlex.quote

    lines = ["", "DONE ON THIS MACHINE ONLY. Nothing is committed, pushed or deployed yet.", "",
             f"Folder:  {root}",
             f"Branch:  {branch or '(none)'}",
             "Files to ship:"] + [f"  {f}" for f in files]
    for note in notes:
        lines += ["", note]
    if before_steps:
        lines += ["", "FIRST, before the steps below:"] + [f"  {s}" for s in before_steps]
    lines += ["", "To ship them, run these one at a time. If one fails, stop there.", ""]
    steps = [("Go to the folder", f"cd {q(root)}")]
    if on_main:
        steps.append(("Make a new branch. Your uncommitted changes come with you; no stash is needed", f"git switch -c {q(target)}"))
    steps += [
        ("Run the checks", "scripts/preflight.sh --strict"),
        ("Choose these files for the commit", "git add -- " + " ".join(q(f) for f in files)),
        ("Commit them (only them, even if something else was already chosen)",
         f"git commit -m {q(message)} -- " + " ".join(q(f) for f in files)),
        ("Send the branch to GitHub", f"git push -u {q(remote)} {q(target)}"),
        ("Open a pull request (needs GitHub's gh; or use the link the push printed; skip if this branch already has one)",
         f"gh pr create --base main --head {q(target)} --fill"),
    ]
    for i, (why, command) in enumerate(steps, 1):
        lines += [f"{i}. {why}:", f"   {command}", ""]
    lines.append("Then read the pull request on GitHub and merge it. Merging is what deploys: hosts apply it within about 20 minutes.")
    if after:
        lines += ["", "AFTER you have merged:"] + [f"  {s}" for s in after]
    return "\n".join(lines)


def text(root, paths, message, new_branch, **extra):
    files = changed_files(root, paths)
    if not files:
        return "No files changed, so there is nothing to commit."
    return _render(root, files, message, new_branch, **extra)


def since(root, before, message, new_branch, later_files=(), **extra):
    """Steps for what changed after snapshot() `before`. later_files are ones the person still has to create first."""
    now = snapshot(root)
    mine = [f for f, h in now.items() if f not in before or before[f] != h]
    files = mine + [f for f in later_files if f not in mine]
    if not files:
        return "This run changed no files, so there is nothing new to commit."
    notes = []
    mixed = [f for f in mine if f in before]
    if mixed:
        notes.append("CHECK: these already had uncommitted changes before this run, which would be committed too "
                     "(look with: git diff): " + ", ".join(mixed))
    others = [f for f in now if f not in files]
    if others:
        notes.append("Left out, because this run did not change them (add them yourself if they belong): " + ", ".join(sorted(others)))
    return _render(root, files, message, new_branch, notes=notes, **extra)
