#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path


def get_changed_python_files(target_branch: str = "main") -> list[str]:
    """Retrieves modified, staged, and untracked Python files compared to target_branch."""
    # 1. Get changed files compared to target branch
    git_diff_cmd = ["git", "diff", "--name-only", "--diff-filter=d", target_branch]
    # 2. Get uncommitted staged/unstaged changes
    git_status_cmd = ["git", "diff", "--name-only", "--diff-filter=d", "HEAD"]
    # 3. Get untracked files
    git_untracked_cmd = ["git", "ls-files", "--others", "--exclude-standard"]

    changed_files = set()

    for cmd in [git_diff_cmd, git_status_cmd, git_untracked_cmd]:
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                filepath = line.strip()
                if filepath.endswith(".py") and Path(filepath).exists():
                    changed_files.add(filepath)

    return sorted(list(changed_files))


def run_mypy_on_files(files: list[str]) -> int:
    """Executes mypy on the target file list."""
    if not files:
        print("✨ No changed Python files detected.")
        return 0

    print(f"🔍 Running mypy on {len(files)} changed file(s):")
    for f in files:
        print(f"  • {f}")
    print("-" * 50)

    # Execute mypy passing the list of changed files
    mypy_cmd = ["mypy"] + files
    result = subprocess.run(mypy_cmd)
    return result.returncode


if __name__ == "__main__":
    # Allows passing target branch as an argument (e.g., python run_mypy_changed.py master)
    branch = sys.argv[1] if len(sys.argv) > 1 else "main"
    exit_code = run_mypy_on_files(get_changed_python_files(branch))
    sys.exit(exit_code)
