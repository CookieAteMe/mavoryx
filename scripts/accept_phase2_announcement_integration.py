"""Offline compatibility acceptance for the fixed Phase 2 announcement candidate."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_SHA = "c3ce7780173e56ace4139269c698ef95daa2936a"
PHASE2_SHA = "f7696da3e862c947e626db3fa3df0b896fa45149"
ANNOUNCEMENT_SHA = "c921baea9456728025c6ec160d9e66e3f4e8f36d"
ACCEPTANCE_SOURCE_SHA = "8d2f514bea0bd0695192ce188e493cf47fa72856"
FOCUSED = (
    "research/test_announcements.py",
    "research/test_agent.py",
    "research/test_filters.py",
    "research/test_news.py",
    "research/test_agent_acceptance.py",
    "research/test_public_notice_acceptance.py",
    "research/test_announcement_candidate_acceptance.py",
)
DEMOS = (
    "research.demo_agent",
    "research.demo_announcements",
    "research.demo_event_time",
)
ACCEPTANCE_FILES = (
    "research/accept_phase2.py",
    "research/accept_public_notice_fixtures.py",
    "research/test_agent_acceptance.py",
    "research/test_public_notice_acceptance.py",
    "research/test_announcement_candidate_acceptance.py",
    "scripts/accept_phase2_announcement_integration.py",
    "docs/phase2-announcement-integration-acceptance.md",
)


def run(name: str, command: list[str]) -> dict:
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=False)
    output = result.stdout + result.stderr
    count_lines = [line.strip() for line in output.splitlines()
                   if re.search(r"\b\d+ passed\b", line)]
    counts = {"passed": 0, "failed": 0, "xfailed": 0, "xpassed": 0,
              "subtests_passed": 0}
    if count_lines:
        for value, label in re.findall(
            r"(\d+) (passed|failed|xfailed|xpassed|subtests passed)", count_lines[-1]
        ):
            key = "subtests_passed" if label == "subtests passed" else label
            counts[key] += int(value)
    return {"name": name, "command": command, "exit_status": result.returncode,
            "counts": counts, "output": output}


def git_metadata(commit: str) -> dict:
    result = subprocess.run(
        ["git", "show", "-s", "--format=%H%x00%P%x00%T", commit],
        cwd=ROOT, text=True, capture_output=True, check=True,
    )
    full_sha, parents, tree_sha = result.stdout.strip().split("\x00")
    return {"sha": full_sha, "parents": parents.split(), "tree_sha": tree_sha}


def main() -> int:
    started = datetime.now(UTC).isoformat()
    evidence_dir = ROOT / "acceptance-evidence" / "phase2-announcement"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    pytest_prefix = ["uv", "run", "--locked", "--offline", "pytest",
                     "-p", "no:cacheprovider", "-q"]
    suites = [run("focused_contract", [*pytest_prefix, *FOCUSED]),
              run("full_regression", pytest_prefix)]
    for module in DEMOS:
        suites.append(run(f"demo:{module}", ["uv", "run", "--locked", "--offline",
                                              "python", "-B", "-m", module]))

    for index, suite in enumerate(suites):
        evidence_path = evidence_dir / f"{index:02d}-{suite['name'].replace(':', '-')}.txt"
        evidence_path.write_text(suite.pop("output"), encoding="utf-8")
        suite["evidence_file"] = str(evidence_path)

    files = {}
    for relative in ACCEPTANCE_FILES:
        path = ROOT / relative
        if path.is_file():
            files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    failed = [suite for suite in suites if suite["exit_status"] != 0]
    summary = {
        "started_at": started,
        "finished_at": datetime.now(UTC).isoformat(),
        "baseline_sha": BASELINE_SHA,
        "phase2_sha": PHASE2_SHA,
        "announcement_sha": ANNOUNCEMENT_SHA,
        "acceptance_source_sha": ACCEPTANCE_SOURCE_SHA,
        "composition": "c3ce778 -> f7696da -> f6dc47c -> c921bae product chain; overlay independent research acceptance files from 8d2f514; exclude P0 implementation and tests",
        "fixed_commit_metadata": [git_metadata(commit) for commit in (
            BASELINE_SHA, PHASE2_SHA,
            "f6dc47c20bb883c5e9eeff9d0c4ba5699329b11e", ANNOUNCEMENT_SHA,
            ACCEPTANCE_SOURCE_SHA,
        )],
        "uv_lock_blob_sha": subprocess.run(
            ["git", "rev-parse", f"{ANNOUNCEMENT_SHA}:uv.lock"],
            cwd=ROOT, text=True, capture_output=True, check=True,
        ).stdout.strip(),
        "excluded_paths": ["mavoryx/paper.py", "mavoryx/market/binance_public.py",
                           "mavoryx/market/models.py", "mavoryx/scenario.py",
                           "mavoryx/storage.py", "tests/test_p0_funding_acceptance.py",
                           "tests/test_p0_funding_schedule_acceptance.py"],
        "acceptance_file_sha256": files,
        "suites": suites,
        "xfail_contract": {
            "test": "research.test_public_notice_acceptance.test_pending_product_adapter_contract",
            "pytest_reason": "research.agent has no public-notice version/conflict/threshold contract yet",
            "observed_root_cause": "ImportError: cannot import name recommend_public_notices from research.agent",
            "scope": "legacy recommend_public_notices alias only",
            "current_interfaces_tested": ["research.agent.recommend",
                                          "research.announcements.semantic_evidence"],
            "import_failure_evidence": str(evidence_dir / "05-legacy-alias-import.txt"),
            "import_failure_evidence_sha256": hashlib.sha256(
                (evidence_dir / "05-legacy-alias-import.txt").read_bytes()
            ).hexdigest(),
        },
        "result": "passed_with_pending_xfail" if not failed else "failed",
        "exit_status": 0 if not failed else 1,
    }
    summary_path = evidence_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return summary["exit_status"]


if __name__ == "__main__":
    raise SystemExit(main())
