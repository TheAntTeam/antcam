#!/usr/bin/env python3
"""Apply the local SolidCraft patches required by the binding.

The SolidCraft checkout in ``third_party/solidcraft`` is pinned to v0.22.1 and is
not committed. This script applies the patches in ``third_party/patches`` in a
stable order and is safe to run more than once.

Usage, from ``src/antcam_rc4``:

    python tools/apply_solidcraft_patches.py

On Windows:

    python tools\\apply_solidcraft_patches.py
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CHECKOUT = ROOT / "third_party" / "solidcraft"
DEFAULT_PATCHES = ROOT / "third_party" / "patches"


def git(checkout: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=checkout,
        text=True,
        capture_output=True,
        check=False,
    )


def apply_patch(checkout: Path, patch: Path) -> bool:
    reverse = git(checkout, "apply", "--check", "--reverse", str(patch))
    if reverse.returncode == 0:
        print(f"already applied: {patch.name}")
        return True

    check = git(checkout, "apply", "--check", str(patch))
    if check.returncode != 0:
        print(f"cannot apply: {patch.name}", file=sys.stderr)
        if check.stderr:
            print(check.stderr.rstrip(), file=sys.stderr)
        return False

    apply = git(checkout, "apply", str(patch))
    if apply.returncode != 0:
        print(f"failed to apply: {patch.name}", file=sys.stderr)
        if apply.stderr:
            print(apply.stderr.rstrip(), file=sys.stderr)
        return False

    print(f"applied: {patch.name}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--checkout",
        type=Path,
        default=DEFAULT_CHECKOUT,
        help=f"SolidCraft checkout (default: {DEFAULT_CHECKOUT})",
    )
    parser.add_argument(
        "--patches",
        type=Path,
        default=DEFAULT_PATCHES,
        help=f"patch directory (default: {DEFAULT_PATCHES})",
    )
    args = parser.parse_args()

    checkout = args.checkout.resolve()
    if not (checkout / ".git").exists():
        print(f"not a git checkout: {checkout}", file=sys.stderr)
        return 1

    patches = sorted(args.patches.glob("*.patch"))
    if not patches:
        print(f"no patches in: {args.patches}", file=sys.stderr)
        return 1

    if not all(apply_patch(checkout, patch) for patch in patches):
        return 1

    print(f"SolidCraft patches ready in: {checkout}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
