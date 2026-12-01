"""What a setup script says when it has changed files: where they are, and the exact commands to ship them."""
import shlex
import subprocess


def git(root, *args):
    try:
        p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.rstrip("\n") if p.returncode == 0 else ""


def changed_files(root, paths):
    """Those of paths (relative to root) that git sees as changed or new."""
    out = git(root, "status", "--porcelain", "--untracked-files=all", "--", *paths)
    return [line[3:] for line in out.splitlines()]


def text(root, paths, message, new_branch):
    files = changed_files(root, paths)
    if not files:
        return "No files changed, so there is nothing to commit."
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
             "Changed files:"] + [f"  {f}" for f in files] + ["",
             "To ship them, run these one at a time. If one fails, stop there.", ""]
    steps = [("Go to the folder", f"cd {q(root)}")]
    if on_main:
        steps.append((f"Make a new branch. Your uncommitted changes come with you; no stash is needed", f"git switch -c {q(target)}"))
    steps += [
        ("Run the checks", "scripts/preflight.sh --strict"),
        ("Choose these files for the commit", "git add -- " + " ".join(q(f) for f in files)),
        ("Commit them", f"git commit -m {q(message)}"),
        ("Send the branch to GitHub", f"git push -u {q(remote)} {q(target)}"),
        ("Open a pull request (needs GitHub's gh; or use the link that the push printed)", f"gh pr create --base main --head {q(target)} --fill"),
    ]
    for i, (why, command) in enumerate(steps, 1):
        lines += [f"{i}. {why}:", f"   {command}", ""]
    lines.append("Then read the pull request on GitHub and merge it. Merging is what deploys: hosts apply it within about 20 minutes.")
    return "\n".join(lines)
