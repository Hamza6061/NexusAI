"""Compare Docker Scout SARIF findings against a reviewed baseline."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

WATCHED = {"CRITICAL", "HIGH"}
SEVERITIES = WATCHED | {"MEDIUM", "LOW", "UNSPECIFIED"}


def finding_keys(report):
    if report["version"] != "2.1.0" or not report["runs"]:
        raise ValueError("Invalid or empty SARIF report.")

    findings = set()

    for run in report["runs"]:
        rules = run["tool"]["driver"]["rules"]

        if any(
            item.get("executionSuccessful") is False
            for item in run.get("invocations", [])
        ):
            raise ValueError("Scanner execution failed.")

        for result in run["results"]:
            index = result["ruleIndex"]
            identifier = result["ruleId"]

            if not 0 <= index < len(rules):
                raise ValueError("Invalid SARIF rule index.")

            if rules[index]["id"] != identifier:
                raise ValueError("SARIF rule mismatch.")

            fields = {}

            for line in result["message"]["text"].splitlines():
                name, separator, value = line.partition(":")

                if separator:
                    name = name.strip()
                    if name in fields:
                        raise ValueError("Duplicate report field.")
                    fields[name] = value.strip()

            severity = fields["Severity"]
            package = fields["Package"]

            if (
                fields["Vulnerability"] != identifier
                or severity not in SEVERITIES
                or not package.startswith("pkg:")
            ):
                raise ValueError("Invalid vulnerability record.")

            if severity in WATCHED:
                findings.add((identifier, unquote(package), severity))

    return findings


def baseline_keys(groups):
    findings = set()

    for group in groups:
        if group["severity"] not in WATCHED:
            raise ValueError("Invalid baseline severity.")

        if not group["reason"].strip():
            raise ValueError("Missing baseline justification.")

        for identifier in group["ids"]:
            key = (
                identifier,
                unquote(group["package"]),
                group["severity"],
            )

            if key in findings:
                raise ValueError("Duplicate baseline entry.")

            findings.add(key)

    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    baseline_path = Path(__file__).with_name("security_baseline.json")
    baseline = json.loads(baseline_path.read_text())

    today = datetime.now(UTC).date()
    deadline = datetime.fromisoformat(baseline["review_by"]).date()

    if today > deadline:
        raise ValueError("Security baseline review has expired.")

    failed = False

    for image in ("app", "proxy"):
        report = json.loads((args.reports / f"{image}.sarif.json").read_text())

        observed = finding_keys(report)
        expected = baseline_keys(baseline["images"][image])
        unexpected = observed - expected
        resolved = expected - observed

        print(f"\n{image.upper()}: {len(observed)} critical/high findings")

        for record in sorted(unexpected):
            print("NEW:", *record)

        for record in sorted(resolved):
            print("NO LONGER REPORTED:", *record)

        for record in sorted(observed & expected):
            print("KNOWN:", *record)

        if unexpected or (args.strict and observed):
            failed = True

    if failed:
        raise SystemExit("FAIL: Container security gate.")

    print("\nPASS: Container security regression check.")
    print("Known findings are not certification of release safety.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise SystemExit(f"FAIL: Invalid security evidence: {exc}") from exc
