"""Cross-repository prepare-commit-msg hook installer and uninstaller."""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Final

MANAGED_MARKER: Final[str] = "# whackiest-managed-hook"
BACKUP_SUFFIX: Final[str] = ".pre-whackiest"


def _resolve_hooks_dir(target_repo: Path) -> Path:
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=target_repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if top.returncode != 0 or not top.stdout.strip():
        raise RuntimeError(f"Not a git repository: {target_repo}")
    repo_root = Path(top.stdout.strip()).resolve()

    hooks_proc = subprocess.run(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if hooks_proc.returncode != 0 or not hooks_proc.stdout.strip():
        return repo_root / ".git" / "hooks"
    hooks_path = Path(hooks_proc.stdout.strip())
    if not hooks_path.is_absolute():
        hooks_path = (repo_root / hooks_path).resolve()
    return hooks_path


def _toolkit_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _render_shim(toolkit_root: Path, has_chained_backup: bool) -> str:
    quoted_root = shlex.quote(str(toolkit_root))
    lines = [
        "#!/usr/bin/env sh",
        MANAGED_MARKER,
        "set -eu",
        "",
        f"TOOLKIT_ROOT={quoted_root}",
        'export PYTHONPATH="$TOOLKIT_ROOT${PYTHONPATH:+:$PYTHONPATH}"',
        'python3 -m tools.whackiest.commit_classifier "$@"',
        "",
    ]
    if has_chained_backup:
        lines.extend(
            [
                'HOOK_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"',
                f'CHAINED="$HOOK_DIR/prepare-commit-msg{BACKUP_SUFFIX}"',
                'if [ -x "$CHAINED" ]; then',
                '  "$CHAINED" "$@"',
                "fi",
                "",
            ]
        )
    return "\n".join(lines)


def _is_managed_hook(hook_path: Path) -> bool:
    if not hook_path.is_file():
        return False
    try:
        return MANAGED_MARKER in hook_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def install_hook(
    target_repo: Path,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> list[str]:
    """Install the wHACKiest prepare-commit-msg hook into target_repo."""
    hooks_dir = _resolve_hooks_dir(target_repo)
    hook_path = hooks_dir / "prepare-commit-msg"
    backup_path = hooks_dir / f"prepare-commit-msg{BACKUP_SUFFIX}"
    actions: list[str] = []

    has_backup = backup_path.exists()
    if hook_path.exists() and not _is_managed_hook(hook_path):
        if has_backup and not force:
            raise RuntimeError(
                f"Existing backup already present at {backup_path}; re-run with --force to overwrite."
            )
        actions.append(f"backup {hook_path} -> {backup_path}")
        if not dry_run:
            hooks_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(hook_path), str(backup_path))
        has_backup = True

    shim = _render_shim(_toolkit_root(), has_chained_backup=has_backup)
    actions.append(f"write {hook_path}")
    if not dry_run:
        hooks_dir.mkdir(parents=True, exist_ok=True)
        hook_path.write_text(shim, encoding="utf-8")
        if os.name != "nt":
            mode = hook_path.stat().st_mode
            hook_path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return actions


def uninstall_hook(target_repo: Path, *, dry_run: bool = False) -> list[str]:
    """Remove the wHACKiest prepare-commit-msg hook and restore any backup."""
    hooks_dir = _resolve_hooks_dir(target_repo)
    hook_path = hooks_dir / "prepare-commit-msg"
    backup_path = hooks_dir / f"prepare-commit-msg{BACKUP_SUFFIX}"
    actions: list[str] = []

    if hook_path.exists():
        if not _is_managed_hook(hook_path):
            raise RuntimeError(
                f"Hook at {hook_path} is not managed by wHACKiest; refusing removal."
            )
        actions.append(f"remove {hook_path}")
        if not dry_run:
            hook_path.unlink()

    if backup_path.exists():
        actions.append(f"restore {backup_path} -> {hook_path}")
        if not dry_run:
            shutil.move(str(backup_path), str(hook_path))

    return actions


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for installing or uninstalling the Git hook."""
    parser = argparse.ArgumentParser(description="Install wHACKiest prepare-commit-msg Git hook")
    parser.add_argument("--target", type=Path, default=Path("."), help="Target Git repository")
    parser.add_argument("--uninstall", action="store_true", help="Remove hook and restore backup")
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview changes without modifying disk"
    )
    parser.add_argument("--force", action="store_true", help="Overwrite existing backup if present")
    args = parser.parse_args(argv)

    try:
        actions = (
            uninstall_hook(args.target.resolve(), dry_run=args.dry_run)
            if args.uninstall
            else install_hook(args.target.resolve(), dry_run=args.dry_run, force=args.force)
        )
    except RuntimeError as error:
        print(f"whackiest-install: {error}", file=sys.stderr)
        return 1

    prefix = "[dry-run] " if args.dry_run else ""
    if not actions:
        print(f"{prefix}Nothing to change.")
    else:
        for action in actions:
            print(f"{prefix}{action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
