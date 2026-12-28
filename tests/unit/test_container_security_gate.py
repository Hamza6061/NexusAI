"""Regression tests for the container vulnerability policy."""

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "security_gate.py"

SPEC = importlib.util.spec_from_file_location("nexusai_security_gate", SCRIPT)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)

CVE = "CVE-2026-10001"
PACKAGE = "pkg:pypi/example@1.0.0"
KNOWN = (CVE, PACKAGE, "HIGH")


def make_report(*findings):
    identifiers = list(dict.fromkeys(item[0] for item in findings))

    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"rules": [{"id": item} for item in identifiers]}},
                "results": [
                    {
                        "ruleId": identifier,
                        "ruleIndex": identifiers.index(identifier),
                        "message": {
                            "text": (
                                f"Vulnerability :{identifier}\n"
                                f"Severity :{severity}\n"
                                f"Package :{package}\n"
                            )
                        },
                    }
                    for identifier, package, severity in findings
                ],
            }
        ],
    }


def test_extract_high_finding():
    assert gate.finding_keys(make_report(KNOWN)) == {KNOWN}


def test_ignore_lower_severity():
    report = make_report(
        (CVE, PACKAGE, "LOW"),
        (CVE, PACKAGE, "MEDIUM"),
    )
    assert gate.finding_keys(report) == set()


def test_same_cve_different_packages():
    second = (CVE, "pkg:pypi/other@2.0.0", "HIGH")
    assert gate.finding_keys(make_report(KNOWN, second)) == {KNOWN, second}


def test_duplicate_findings_deduplicated():
    assert gate.finding_keys(make_report(KNOWN, KNOWN)) == {KNOWN}


def test_encoded_package_identity():
    encoded = (CVE, "pkg:deb/debian/example@1%2B2", "HIGH")
    decoded = (CVE, "pkg:deb/debian/example@1+2", "HIGH")

    assert gate.finding_keys(make_report(encoded)) == {decoded}


def test_invalid_rule_index():
    report = make_report(KNOWN)
    report["runs"][0]["results"][0]["ruleIndex"] = 99

    with pytest.raises(ValueError, match="rule index"):
        gate.finding_keys(report)


def test_rule_mismatch():
    report = make_report(KNOWN)
    report["runs"][0]["tool"]["driver"]["rules"][0]["id"] = "OTHER"

    with pytest.raises(ValueError, match="rule mismatch"):
        gate.finding_keys(report)


def test_failed_scanner_execution():
    report = make_report(KNOWN)
    report["runs"][0]["invocations"] = [{"executionSuccessful": False}]

    with pytest.raises(ValueError, match="Scanner execution failed"):
        gate.finding_keys(report)


def test_invalid_sarif():
    with pytest.raises(ValueError):
        gate.finding_keys({"version": "1.0", "runs": []})


def test_unknown_severity():
    with pytest.raises(ValueError):
        gate.finding_keys(make_report((CVE, PACKAGE, "UNKNOWN")))


def test_missing_report_field():
    report = make_report(KNOWN)
    report["runs"][0]["results"][0]["message"]["text"] = (
        f"Vulnerability :{CVE}\nSeverity :HIGH\n"
    )

    with pytest.raises(KeyError):
        gate.finding_keys(report)


@pytest.fixture
def run_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "__file__", str(tmp_path / "security_gate.py"))

    def run(*findings, strict=False, expired=False):
        today = datetime.now(UTC).date()
        review = today + timedelta(days=-1 if expired else 14)

        baseline = {
            "review_by": review.isoformat(),
            "images": {
                "app": [
                    {
                        "package": PACKAGE,
                        "severity": "HIGH",
                        "ids": [CVE],
                        "reason": "Synthetic test exception.",
                    }
                ],
                "proxy": [],
            },
        }

        (tmp_path / "security_baseline.json").write_text(json.dumps(baseline))
        (tmp_path / "app.sarif.json").write_text(json.dumps(make_report(*findings)))
        (tmp_path / "proxy.sarif.json").write_text(json.dumps(make_report()))

        arguments = [
            str(SCRIPT),
            "--reports",
            str(tmp_path),
        ]

        if strict:
            arguments.append("--strict")

        monkeypatch.setattr(sys, "argv", arguments)
        gate.main()

    return run


def test_known_baseline_passes(run_gate, capsys):
    run_gate(KNOWN)
    assert "PASS:" in capsys.readouterr().out


def test_new_cve_blocked(run_gate):
    new = ("CVE-2026-10002", PACKAGE, "HIGH")

    with pytest.raises(SystemExit, match="FAIL"):
        run_gate(KNOWN, new)


def test_changed_package_version_blocked(run_gate):
    changed = (CVE, "pkg:pypi/example@2.0.0", "HIGH")

    with pytest.raises(SystemExit, match="FAIL"):
        run_gate(changed)


def test_severity_escalation_blocked(run_gate):
    critical = (CVE, PACKAGE, "CRITICAL")

    with pytest.raises(SystemExit, match="FAIL"):
        run_gate(critical)


def test_expired_baseline_blocked(run_gate):
    with pytest.raises(ValueError, match="expired"):
        run_gate(KNOWN, expired=True)


def test_strict_mode_blocks_known_findings(run_gate):
    with pytest.raises(SystemExit, match="FAIL"):
        run_gate(KNOWN, strict=True)


def test_resolved_findings_pass_strict_mode(run_gate, capsys):
    run_gate(strict=True)
    assert "NO LONGER REPORTED:" in capsys.readouterr().out


def test_duplicate_baseline_rejected():
    group = {
        "package": PACKAGE,
        "severity": "HIGH",
        "ids": [CVE, CVE],
        "reason": "Synthetic test.",
    }

    with pytest.raises(ValueError, match="Duplicate"):
        gate.baseline_keys([group])


def test_missing_justification_rejected():
    group = {
        "package": PACKAGE,
        "severity": "HIGH",
        "ids": [CVE],
        "reason": "",
    }

    with pytest.raises(ValueError, match="justification"):
        gate.baseline_keys([group])
