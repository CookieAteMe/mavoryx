"""Offline acceptance entry for the Phase 2 read-only research agent."""
from __future__ import annotations
import json
import subprocess
import sys

COMMANDS = (
    [sys.executable, "-B", "-m", "research.demo_agent"],
    [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
     "research/test_agent.py", "research/test_agent_acceptance.py",
     "research/test_filters.py", "research/test_news.py"],
)

def main() -> None:
    results = []
    for command in COMMANDS:
        completed = subprocess.run(command, check=False, text=True, capture_output=True)
        results.append({"command": command, "returncode": completed.returncode,
                        "stdout": completed.stdout, "stderr": completed.stderr})
        if completed.returncode:
            print(json.dumps({"ok": False, "results": results}, indent=2))
            raise SystemExit(completed.returncode)
    print(json.dumps({"ok": True, "results": results}, indent=2))

if __name__ == "__main__":
    main()
