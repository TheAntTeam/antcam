#!/usr/bin/env python3
"""Regenerate ``kernel/THIRD-PARTY.md``: Rust crates shipped in the ``antcam_solidcraft`` wheel.

Lists the normal (non-dev, non-build) dependency closure of ``kernel/crates/py`` with version,
licence and repository, using ``cargo metadata``. Run from ``src/antcam_rc4`` after changing
``kernel/Cargo.lock``:

    python tools/kernel_third_party.py
"""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / "kernel"
OUTPUT = KERNEL / "THIRD-PARTY.md"
BINDING = "antcam-solidcraft"


def _metadata() -> dict:
    result = subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked"],
        cwd=KERNEL,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _shipped(metadata: dict) -> list[tuple[str, str, str, str]]:
    members = set(metadata["workspace_members"])
    packages = {package["id"]: package for package in metadata["packages"]}
    nodes = {node["id"]: node for node in metadata["resolve"]["nodes"]}
    root = next(pid for pid in members if packages[pid]["name"] == BINDING)
    seen: set[str] = set()
    stack = [root]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        for dep in nodes[pid]["deps"]:
            if any(kind["kind"] is None for kind in dep["dep_kinds"]):
                stack.append(dep["pkg"])
    rows = {
        (
            packages[pid]["name"],
            packages[pid]["version"],
            packages[pid]["license"] or "?",
            packages[pid]["repository"] or "",
        )
        for pid in seen
        if pid not in members
    }
    return sorted(rows)


def main() -> None:
    rows = _shipped(_metadata())
    licences = Counter(row[2] for row in rows)
    lines = [
        "# Dipendenze Rust di terze parti",
        "",
        "Generato da `tools/kernel_third_party.py` (non modificare a mano).",
        "",
        f"Crate compilati nel modulo `antcam_solidcraft` (dipendenze normali di `{BINDING}`, "
        "esclusi i crate del workspace). I crate in `vendor/` sono copie locali con modifiche "
        "(vedi `vendor/README.md`); le loro licenze sono nelle rispettive cartelle.",
        "",
        "## Riepilogo licenze",
        "",
        "| Licenza | Crate |",
        "|---|---:|",
        *(f"| {licence} | {count} |" for licence, count in licences.most_common()),
        "",
        "## Crate",
        "",
        "| Crate | Versione | Licenza | Repository |",
        "|---|---|---|---|",
        *(f"| {name} | {version} | {licence} | {repo} |" for name, version, licence, repo in rows),
        "",
    ]
    OUTPUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"{OUTPUT.relative_to(ROOT)}: {len(rows)} crates")


if __name__ == "__main__":
    main()
