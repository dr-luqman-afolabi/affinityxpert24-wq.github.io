"""Generate docs/authz-matrix.md from openapi.yaml (+ policy.json). `--check` fails if the committed file is stale."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "authz-matrix.md"
METHODS = ("get", "post", "put", "patch", "delete")
# Roles that exist in the PRD/OpenAPI but not yet in the prototype-derived policy.json (added in B1 with their permissions).
PLANNED_ROLES: frozenset[str] = frozenset()


def build() -> str:
    spec = yaml.safe_load((ROOT / "openapi.yaml").read_text(encoding="utf-8"))
    policy = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
    roles = sorted(
        {
            r
            for item in spec["paths"].values()
            for op in item.values()
            if isinstance(op, dict)
            for r in op.get("x-roles", [])
        }
    )
    lines = [
        "# Authorisation matrix (generated — do not edit)",
        "",
        "Source: `openapi.yaml` (`x-roles`, `x-audit`). Regenerate with `python tools/authz_matrix.py`.",
        "A blank cell means **denied** (deny by default). Roles marked † are planned and not yet in `policy.json`.",
        "",
        "| Method | Path | " + " | ".join(r + ("†" if r in PLANNED_ROLES else "") for r in roles) + " | Audited |",
        "|---|---|" + "---|" * (len(roles) + 1),
    ]
    for path, item in sorted(spec["paths"].items()):
        for method in METHODS:
            op = item.get(method)
            if not op:
                continue
            cells = ["✔" if r in op["x-roles"] else "" for r in roles]
            lines.append(
                f"| {method.upper()} | `{path}` | "
                + " | ".join(cells)
                + f" | {'yes' if op.get('x-audit') else ('read' if method == 'get' or op.get('x-read-only') else ('own inbox' if op.get('x-audit-exempt') else 'NO'))} |"
            )
    lines += ["", f"Policy roles: {', '.join(sorted(policy['permissions']))}.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    text = build()
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            sys.exit("docs/authz-matrix.md is stale: run `python tools/authz_matrix.py`")
        print("authz-matrix.md up to date")
    else:
        OUT.write_text(text, encoding="utf-8")
        print(f"wrote {OUT}")
