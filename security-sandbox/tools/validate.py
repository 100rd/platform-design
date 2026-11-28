#!/usr/bin/env python3
"""Validate security-sandbox contracts (ADR-0060).

Usage:
  validate.py                      # self-test: all fixtures must pass/fail as named
  validate.py FILE.json [...]      # validate documents; kind is taken from the document

Schema validation is followed by semantic checks that JSON Schema cannot express.
Exit code 0 = all good, 1 = at least one failure.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent.parent
SCHEMAS = {
    "ScanRun": ROOT / "contracts" / "scan-run.schema.json",
    "SecurityFinding": ROOT / "contracts" / "finding.schema.json",
}
MAX_APPROVAL_WINDOW = timedelta(hours=72)


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def semantic_scan_run(doc: dict) -> list[str]:
    errors: list[str] = []
    auth = doc["authorization"]
    approved, expires = _ts(auth["approvedAt"]), _ts(auth["expiresAt"])
    if expires <= approved:
        errors.append("authorization.expiresAt must be after approvedAt")
    if expires - approved > MAX_APPROVAL_WINDOW:
        errors.append("authorization window exceeds 72h")
    ids = [t["id"] for t in doc["scope"]["targets"]]
    if len(ids) != len(set(ids)):
        errors.append("scope.targets ids must be unique")
    for cred in doc.get("credentials", []):
        if cred["targetId"] not in ids:
            errors.append(f"credentials.targetId '{cred['targetId']}' is not a declared target")
    if doc["scope"]["mode"] == "active" and doc["scope"]["environment"] == "dev":
        errors.append("active mode is allowed only in preview or staging")
    if not doc["output"]["evidenceBucketPrefix"].endswith(f"/{doc['runId']}/"):
        errors.append("output.evidenceBucketPrefix must end with /<runId>/")
    return errors


def semantic_finding(doc: dict) -> list[str]:
    errors: list[str] = []
    if _ts(doc["lastSeen"]) < _ts(doc["firstSeen"]):
        errors.append("lastSeen is before firstSeen")
    status = doc["status"]
    if status["state"] == "accepted-risk" and _ts(status["expiresAt"]) <= _ts(doc["lastSeen"]):
        errors.append("accepted-risk has already expired")
    return errors


SEMANTIC = {"ScanRun": semantic_scan_run, "SecurityFinding": semantic_finding}


def validate(doc: dict) -> list[str]:
    kind = doc.get("kind")
    if kind not in SCHEMAS:
        return [f"unknown kind {kind!r}"]
    schema = json.loads(SCHEMAS[kind].read_text())
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = [
        f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
        for e in sorted(validator.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    ]
    if errors:
        return errors
    return SEMANTIC[kind](doc)


def self_test() -> int:
    for schema_path in SCHEMAS.values():
        Draft202012Validator.check_schema(json.loads(schema_path.read_text()))
    failures = 0
    for expected in ("valid", "invalid"):
        for path in sorted((ROOT / "fixtures" / expected).glob("*.json")):
            errors = validate(json.loads(path.read_text()))
            ok = (not errors) if expected == "valid" else bool(errors)
            mark = "ok  " if ok else "FAIL"
            detail = "" if expected == "valid" or not errors else f"  <- {errors[0]}"
            print(f"{mark} {expected:7} {path.name}{detail}")
            if not ok:
                failures += 1
                for err in errors:
                    print(f"       {err}")
    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


def main(argv: list[str]) -> int:
    if not argv:
        return self_test()
    failures = 0
    for name in argv:
        errors = validate(json.loads(Path(name).read_text()))
        print(f"{'ok  ' if not errors else 'FAIL'} {name}")
        for err in errors:
            print(f"       {err}")
        failures += bool(errors)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
