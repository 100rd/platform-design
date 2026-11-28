#!/usr/bin/env python3
"""Default security gate over SecurityFinding documents (ADR-0060).

Usage: gate.py [--now ISO8601] FINDINGS_DIR

Blocks (exit 1) when any valid finding is:
  - severity critical/high, confidence confirmed/likely, and state new/triaged/in-progress, or
  - accepted-risk whose expiresAt has passed (an expired exception re-opens the finding).
Invalid documents also fail the gate: a broken adapter must not produce a green run.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate import _ts, validate  # noqa: E402

BLOCKING_SEVERITY = {"critical", "high"}
BLOCKING_CONFIDENCE = {"confirmed", "likely"}
OPEN_STATES = {"new", "triaged", "in-progress"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("findings_dir", type=Path)
    parser.add_argument("--now", help="override current time (tests)")
    args = parser.parse_args()
    now = _ts(args.now) if args.now else datetime.now(timezone.utc)

    blocking, invalid, total = [], [], 0
    seen: dict[str, Path] = {}
    for path in sorted(args.findings_dir.glob("*.json")):
        total += 1
        try:
            doc = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            invalid.append((path.name, f"not JSON: {exc}"))
            continue
        if not isinstance(doc, dict) or doc.get("kind") != "SecurityFinding":
            invalid.append((path.name, "not a SecurityFinding document"))
            continue
        errors = validate(doc)
        # An expired accepted-risk is reported as blocking, not as a broken document.
        errors = [e for e in errors if e != "accepted-risk has already expired"]
        if errors:
            invalid.append((path.name, errors[0]))
            continue
        fp = doc["fingerprint"]
        if fp in seen:
            invalid.append((path.name, f"duplicate fingerprint, also in {seen[fp].name}"))
            continue
        seen[fp] = path
        state = doc["status"]["state"]
        sev, conf = doc["severity"]["level"], doc["confidence"]
        if state in OPEN_STATES and sev in BLOCKING_SEVERITY and conf in BLOCKING_CONFIDENCE:
            blocking.append((path.name, f"{sev}/{conf} {doc['category']}: {doc['title']}"))
        elif state == "accepted-risk" and _ts(doc["status"]["expiresAt"]) <= now:
            blocking.append((path.name, f"accepted-risk expired: {doc['title']}"))

    for name, why in invalid:
        print(f"INVALID  {name}: {why}")
    for name, why in blocking:
        print(f"BLOCKING {name}: {why}")
    print(f"\n{total} finding(s), {len(blocking)} blocking, {len(invalid)} invalid")
    return 1 if blocking or invalid else 0


if __name__ == "__main__":
    sys.exit(main())
