"""Run P0, Phase 2, and regression suites against isolated candidate trees."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

BASELINE_SHA = "c3ce7780173e56ace4139269c698ef95daa2936a"
DEFAULT_PHASE2_SHA = "f7696da3e862c947e626db3fa3df0b896fa45149"
ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE_TESTS = (
    "tests/test_p0_funding_acceptance.py",
    "research/test_agent_acceptance.py",
    "research/test_public_notice_acceptance.py",
)
ANNOUNCEMENT_ACCEPTANCE_TESTS = (
    "research/test_announcement_candidate_acceptance.py",
)
PHASE2_TESTS = (
    "research/test_agent.py",
    "research/test_announcements.py",
    "research/test_agent_acceptance.py",
    "research/test_public_notice_acceptance.py",
    "research/test_filters.py",
    "research/test_news.py",
)
KEY_TESTS = (
    "tests/test_paper.py",
    "tests/test_storage.py",
    "tests/test_runner.py",
    "tests/test_risk_strategy.py",
)


def git_output(*arguments: str) -> str:
    result = subprocess.run(["git", *arguments], cwd=ROOT, text=True,
                            capture_output=True, check=True)
    return result.stdout.strip()


def archive_tree(commit: str, destination: Path) -> None:
    result = subprocess.run(["git", "archive", "--format=tar", commit], cwd=ROOT,
                            capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace"))
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(result.stdout), mode="r:") as archive:
        archive.extractall(destination, filter="data")


def copy_from_root(relative: str, destination: Path) -> None:
    target = destination / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / relative, target)


def file_sha256(relative: str) -> str:
    return hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()


def run_pytest(name: str, paths: tuple[str, ...] | None, tree: Path, timeout: int) -> dict:
    command = ["uv", "run", "--project", str(tree), "--locked", "--offline",
               "pytest", "-p", "no:cacheprovider", "-q"]
    if paths is not None:
        command.extend(paths)
    environment = os.environ.copy()
    environment.pop("VIRTUAL_ENV", None)
    try:
        result = subprocess.run(command, cwd=tree, env=environment, text=True,
                                capture_output=True, check=False, timeout=timeout)
        output = result.stdout + result.stderr
        lines = [line.strip() for line in output.splitlines()
                 if re.search(r"\bin [0-9.]+s$", line)
                 and re.search(r"\b(?:passed|failed|xfailed|xpassed)\b", line)]
        counts = {"passed": 0, "failed": 0, "xfailed": 0, "xpassed": 0,
                  "subtests_passed": 0}
        if lines:
            for value, label in re.findall(
                r"(\d+) (passed|failed|xfailed|xpassed|subtests passed)", lines[-1]
            ):
                counts["subtests_passed" if label == "subtests passed" else label] += int(value)
        details = [line for line in output.splitlines()
                   if "FAILED" in line or "XFAIL" in line or "XPASS" in line]
        status = "passed" if result.returncode == 0 else "failed"
        if counts["failed"] or counts["xpassed"]:
            status = "failed"
        elif counts["xfailed"]:
            status = "pending"
        return {"name": name, "status": status, "command": command,
                "exit_status": result.returncode, "counts": counts,
                "failure_or_pending": details, "output": output, "timed_out": False}
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or b""
        stderr = exc.stderr or b""
        output = stdout + stderr
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        return {"name": name, "status": "failed", "command": command,
                "exit_status": 124, "counts": {},
                "failure_or_pending": ["command timed out"], "output": output,
                "timed_out": True}


def missing_suite(name: str, paths: tuple[str, ...], tree: Path) -> dict | None:
    missing = [relative for relative in paths if not (tree / relative).is_file()]
    if not missing:
        return None
    return {"name": name, "status": "pending", "command": None, "exit_status": None,
            "counts": {}, "failure_or_pending": ["required tests or interface files missing"],
            "missing_files_or_interfaces": missing}


def record_suite(summary: dict, evidence_dir: Path, suite: dict) -> None:
    name = suite["name"]
    if suite.get("output") is not None:
        evidence_file = evidence_dir / f"{name}.txt"
        evidence_file.write_text(suite.pop("output"))
        suite["evidence_file"] = str(evidence_file)
    summary["suites"].append(suite)
    if suite["status"] == "pending":
        summary["pending"].append({
            "suite": name,
            "details": suite["failure_or_pending"],
            "missing_files_or_interfaces": suite.get("missing_files_or_interfaces", []),
            "evidence_file": suite.get("evidence_file"),
        })
    elif suite["status"] == "failed":
        summary["failures"].append({
            "suite": name,
            "exit_status": suite["exit_status"],
            "details": suite["failure_or_pending"],
            "evidence_file": suite.get("evidence_file"),
        })


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate_sha", help="full 40-character candidate commit SHA")
    parser.add_argument("--phase2-sha", default=DEFAULT_PHASE2_SHA,
                        help="full Phase 2 commit SHA used only for isolated compatibility")
    parser.add_argument("--evidence-dir", type=Path,
                        default=Path("/tmp/mavoryx-candidate-acceptance"))
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    candidate = args.candidate_sha.lower()
    phase2_sha = args.phase2_sha.lower()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    evidence_dir = args.evidence_dir.expanduser().resolve() / f"{candidate}-{timestamp}"
    evidence_dir.mkdir(parents=True, exist_ok=False)
    tests_sha = git_output("rev-parse", "HEAD")
    summary = {
        "candidate_sha": candidate,
        "phase2_compatibility_sha": phase2_sha,
        "test_baseline_sha": BASELINE_SHA,
        "acceptance_tests_sha": tests_sha,
        "acceptance_file_sha256": {
            relative: file_sha256(relative) for relative in ACCEPTANCE_TESTS
        },
        "started_at": datetime.now(timezone.utc).isoformat(),
        "evidence_path": str(evidence_dir),
        "combination": {
            "method": "archive Phase 2 commit, overlay candidate mavoryx/paper.py and tests/test_paper.py, then overlay acceptance test files",
            "candidate_overlaid_paths": ["mavoryx/paper.py", "tests/test_paper.py"],
            "phase2_missing_from_candidate_is_not_counted_as_pass": True,
        },
        "suites": [], "pending": [], "failures": [], "exit_status": 1,
    }

    for label, commit in (("candidate", candidate), ("phase2", phase2_sha)):
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            summary["failures"].append(f"{label} SHA must be a full 40-character lowercase SHA")
        elif subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"],
                            cwd=ROOT, capture_output=True, check=False).returncode:
            summary["failures"].append(f"{label} commit is unavailable in local object database")
    if summary["failures"]:
        summary["result"] = "failed"
        (evidence_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary, indent=2))
        return 1

    if subprocess.run(["git", "merge-base", "--is-ancestor", BASELINE_SHA, candidate],
                      cwd=ROOT, check=False).returncode:
        summary["failures"].append("candidate is not based on the required test baseline")
    summary["candidate_parents"] = git_output(
        "show", "-s", "--format=%P", candidate
    ).split()

    with tempfile.TemporaryDirectory(prefix="mavoryx-accept-") as folder:
        temporary = Path(folder)
        candidate_tree = temporary / "candidate"
        archive_tree(candidate, candidate_tree)
        candidate_full = run_pytest("candidate_full_regression", None, candidate_tree, args.timeout)
        record_suite(summary, evidence_dir, candidate_full)

        for relative in (*ACCEPTANCE_TESTS, *ANNOUNCEMENT_ACCEPTANCE_TESTS):
            copy_from_root(relative, candidate_tree)
        for name, paths in (("p0_funding", (ACCEPTANCE_TESTS[0],)),
                            ("announcement_adapter", (
                                "research/test_announcements.py",
                                *ANNOUNCEMENT_ACCEPTANCE_TESTS,
                            )),
                            ("phase2_contract", PHASE2_TESTS)):
            missing = missing_suite(name, paths, candidate_tree)
            result = missing or run_pytest(name, paths, candidate_tree, args.timeout)
            record_suite(summary, evidence_dir, result)

        combined_tree = temporary / "combined-phase2-p0"
        archive_tree(phase2_sha, combined_tree)
        candidate_overlay_hashes = {}
        for relative in ("mavoryx/paper.py", "tests/test_paper.py"):
            target = combined_tree / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            candidate_file = candidate_tree / relative
            shutil.copyfile(candidate_file, target)
            candidate_overlay_hashes[relative] = hashlib.sha256(candidate_file.read_bytes()).hexdigest()
        for relative in (*ACCEPTANCE_TESTS, *ANNOUNCEMENT_ACCEPTANCE_TESTS):
            copy_from_root(relative, combined_tree)
        summary["combination"]["candidate_overlay_sha256"] = candidate_overlay_hashes
        summary["combination"]["phase2_tree_head_sha"] = phase2_sha
        for name, paths in (("combined_p0_funding", (ACCEPTANCE_TESTS[0],)),
                            ("combined_announcement_adapter", (
                                "research/test_announcements.py",
                                *ANNOUNCEMENT_ACCEPTANCE_TESTS,
                            )),
                            ("combined_phase2_contract", PHASE2_TESTS),
                            ("combined_key_regression", KEY_TESTS),
                            ("combined_full_regression", None)):
            missing = missing_suite(name, paths, combined_tree) if paths is not None else None
            result = missing or run_pytest(name, paths, combined_tree, args.timeout)
            record_suite(summary, evidence_dir, result)

    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    summary["result"] = "failed" if summary["failures"] else "pending" if summary["pending"] else "passed"
    summary["exit_status"] = 0 if summary["result"] == "passed" else 1
    (evidence_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return summary["exit_status"]


if __name__ == "__main__":
    raise SystemExit(main())
