#!/usr/bin/env python3
"""Fail a CI gate when its JUnit test report contains skipped or missing tests."""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: check-junit-no-skips.py REPORT.xml", file=sys.stderr)
        return 2

    report_path = Path(sys.argv[1])
    if not report_path.is_file():
        print(f"CI gate failed: report is missing: {report_path}", file=sys.stderr)
        return 2

    root = ET.parse(report_path).getroot()
    cases = root.findall(".//testcase")
    skipped = [case.get("classname", "") + "." + case.get("name", "")
               for case in cases if case.find("skipped") is not None]
    failures = [case.get("classname", "") + "." + case.get("name", "")
                for case in cases if case.find("failure") is not None]
    errors = [case.get("classname", "") + "." + case.get("name", "")
              for case in cases if case.find("error") is not None]

    if not cases:
        print("CI gate failed: no test cases were reported.", file=sys.stderr)
        return 1
    if skipped:
        print("CI gate failed: skipped tests are not allowed:", file=sys.stderr)
        print("\n".join(f"  - {name}" for name in skipped), file=sys.stderr)
        return 1
    if failures or errors:
        print("CI gate failed: test failures or errors are present.", file=sys.stderr)
        for name in failures + errors:
            print(f"  - {name}", file=sys.stderr)
        return 1

    print(f"CI gate passed: {len(cases)} test cases reported with no skips.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
