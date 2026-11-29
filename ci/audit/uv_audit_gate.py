"""Fail only on critical advisories in a `uv audit --output-format json` report.

    uv audit --locked --output-format json > report.json   # exits 1 when it finds anything
    python3 ci/audit/uv_audit_gate.py report.json

`uv audit` has no severity switch and its report carries no severity, so each advisory is looked up:
a GHSA id (the finding's own id or one of its aliases) in GitHub's advisory database, anything else in
OSV first to find its GHSA alias. An advisory is critical when GitHub labels it "critical" or any of its
CVSS scores is 9.0 or more. Every finding is printed; only critical ones fail.

Exit codes: 0 no critical finding, 1 a critical finding or one whose severity cannot be established
(the gate cannot show it is not critical), 2 the report is not a uv audit report or a lookup failed.
Standard library only. Set GITHUB_TOKEN to raise GitHub's rate limit (60 lookups an hour without it).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field

CRITICAL_SCORE = 9.0
GITHUB_ADVISORY = "https://api.github.com/advisories/{}"
OSV_VULN = "https://api.osv.dev/v1/vulns/{}"


class GateError(Exception):
    pass


@dataclass
class Advisory:
    key: str  # the GHSA id when there is one, else the finding's own id
    ids: list[str] = field(default_factory=list)
    packages: set[str] = field(default_factory=set)
    summary: str = ""
    fixes: set[str] = field(default_factory=set)
    label: str | None = None
    score: float | None = None

    @property
    def critical(self) -> bool:
        return self.label == "critical" or (self.score is not None and self.score >= CRITICAL_SCORE)

    @property
    def known(self) -> bool:
        return self.label is not None or self.score is not None


def _get_json(url: str, headers: dict[str, str] | None = None) -> dict | None:
    request = urllib.request.Request(url, headers={"User-Agent": "agropilot-audit-gate", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise GateError(f"{url}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise GateError(f"{url}: {exc}") from exc


def _ghsa(ids: list[str]) -> str | None:
    return next((i for i in ids if i.startswith("GHSA-")), None)


def group(report: dict) -> list[Advisory]:
    """One entry per advisory: uv lists the same advisory once per database (GHSA-…, PYSEC-…)."""
    findings = report.get("vulnerabilities")
    if not isinstance(findings, list):
        raise GateError("not a uv audit JSON report (no 'vulnerabilities' list)")
    advisories: dict[str, Advisory] = {}
    for finding in findings:
        try:
            ids = [finding["id"], *finding.get("aliases", [])]
            package = f"{finding['dependency']['name']} {finding['dependency']['version']}"
        except (KeyError, TypeError) as exc:
            raise GateError(f"unexpected finding in report: {finding!r}") from exc
        key = _ghsa(ids) or finding["id"]
        advisory = advisories.setdefault(key, Advisory(key))
        advisory.ids.append(finding["id"])
        advisory.packages.add(package)
        advisory.summary = advisory.summary or finding.get("summary") or ""
        advisory.fixes.update(finding.get("fix_versions") or [])
    return list(advisories.values())


def rate(advisory: Advisory, github_headers: dict[str, str]) -> None:
    ghsa = advisory.key if advisory.key.startswith("GHSA-") else None
    if ghsa is None:
        osv = _get_json(OSV_VULN.format(advisory.key)) or {}
        ghsa = _ghsa(osv.get("aliases", []))
        advisory.label = (osv.get("database_specific") or {}).get("severity", "").lower() or None
    if ghsa is None:
        return
    found = _get_json(GITHUB_ADVISORY.format(ghsa), github_headers)
    if found is None:
        return
    advisory.label = found.get("severity") or advisory.label
    cvss = [found.get("cvss") or {}, *((found.get("cvss_severities") or {}).values())]
    scores = [c.get("score") for c in cvss if isinstance(c, dict) and c.get("score")]
    advisory.score = max(scores) if scores else None


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        with open(argv[1], encoding="utf-8") as fh:
            report = json.load(fh)
        advisories = group(report)
        token = os.environ.get("GITHUB_TOKEN")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        for advisory in advisories:
            rate(advisory, headers)
    except (OSError, ValueError, GateError) as exc:
        print(f"audit gate: {exc}", file=sys.stderr)
        return 2

    for advisory in sorted(advisories, key=lambda a: (not a.critical, a.known, -(a.score or 0))):
        mark = "CRITICAL" if advisory.critical else (advisory.label or "unknown").upper()
        score = f"{advisory.score:.1f}" if advisory.score is not None else "-"
        fixes = ", ".join(sorted(advisory.fixes)) or "none"
        print(f"{mark:9} {score:>4}  {', '.join(sorted(advisory.packages))}  {' / '.join(advisory.ids)}")
        print(f"{'':16}{advisory.summary}  (fixed in: {fixes})")
    for status in report.get("adverse_statuses") or []:
        print(f"NOTE      {status}")

    critical = [a.key for a in advisories if a.critical]
    unknown = [a.key for a in advisories if not a.known]
    print(f"\n{len(advisories)} advisories, {len(critical)} critical, {len(unknown)} without a severity")
    if critical:
        print(f"FAIL: critical: {', '.join(critical)}")
    if unknown:
        print(f"FAIL: no severity found, check by hand: {', '.join(unknown)}")
    return 1 if critical or unknown else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
