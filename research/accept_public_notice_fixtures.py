"""Run the isolated offline public-notice acceptance fixtures."""
from __future__ import annotations
import json
import subprocess
import sys


def main() -> None:
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
         "research/test_public_notice_acceptance.py"],
        check=False, text=True, capture_output=True,
    )
    print(json.dumps({"scope": "fixture_only", "product_integration": "pending",
                      "returncode": result.returncode, "stdout": result.stdout,
                      "stderr": result.stderr}, indent=2))
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
