#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
BadWords Automated Test Runner.
Discovers and executes all unit, heuristic, and visual regression tests in tests/.

Runs each test module in an isolated worker process in parallel by default so Qt
widget state and timers never leak across modules and the full suite finishes in ~20-25s.

Usage:
    python3 run_tests.py                 # Parallel full suite (default)
    python3 run_tests.py --changed       # Smart targeted run for git-modified files (fast!)
    python3 run_tests.py --workers 2     # Limit worker processes (recommended on RPi 5)
    python3 run_tests.py --serial        # Single-process unittest run
    python3 run_tests.py --pattern "test_e*.py"
    python3 run_tests.py tests/test_algorithms.py tests/test_data_contracts.py
"""

import argparse
import concurrent.futures
import fnmatch
import glob
import os
import re
import subprocess
import sys
import time
import unittest

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(REPO_ROOT, "src")
TESTS_DIR = os.path.join(REPO_ROOT, "tests")

if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if REPO_ROOT not in sys.path:
    sys.path.insert(1, REPO_ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

_RAN_RE = re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+([0-9.]+)s")


# INVARIANT (Point 22): Each test module MUST run in an isolated subprocess with
# stdin=subprocess.DEVNULL and QT_QPA_PLATFORM=offscreen so Qt state, timers, and
# blocking stdin never leak or stall CI or local verification runs.
def _run_module_subprocess(test_path: str, env: dict, timeout_s: int = 120) -> dict:
    t0 = time.monotonic()
    effective_timeout = timeout_s if timeout_s and timeout_s > 0 else None
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", test_path],
            cwd=REPO_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=effective_timeout,
        )
        elapsed = time.monotonic() - t0
        combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        rc = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - t0
        out_part = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err_part = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        combined = (
            f"[TIMEOUT] Test module exceeded per-module limit of {timeout_s}s and was terminated.\n"
            + out_part
            + ("\n" + err_part if err_part else "")
        )
        rc = 124
        timed_out = True

    m = _RAN_RE.search(combined)
    tests_run = int(m.group(1)) if m else 0
    return {
        "name": os.path.basename(test_path),
        "path": test_path,
        "rc": rc,
        "timed_out": timed_out,
        "tests_run": tests_run,
        "elapsed": elapsed,
        "output": combined,
    }


def _run_serial(pattern: str) -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=TESTS_DIR, pattern=pattern)
    start_time = time.time()
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    elapsed = time.time() - start_time

    print("\n" + "=" * 60)
    print(f" Tests run: {result.testsRun} in {elapsed:.2f}s (serial)")
    if result.wasSuccessful():
        print(" ALL TESTS PASSED! [OK]")
        print("=" * 60)
        return 0
    print(f" FAILURES: {len(result.failures)}, ERRORS: {len(result.errors)}")
    print("=" * 60)
    return 1


def _discover_changed_test_files(all_files: list[str]) -> list[str]:
    """Select only test modules relevant to currently modified/untracked git files."""
    try:
        p1 = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=REPO_ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        raw_lines = (p1.stdout or "").splitlines()
    except Exception:
        return all_files

    changed_paths: list[str] = []
    for line in raw_lines:
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        rel = rel.strip('"')
        if rel:
            changed_paths.append(rel.replace("\\", "/"))

    if not changed_paths:
        return []

    by_name = {os.path.basename(fp): fp for fp in all_files}
    selected: set[str] = set()
    stems_to_scan: set[str] = set()

    for rel in changed_paths:
        base = os.path.basename(rel)
        if rel.startswith("tests/") and base in by_name:
            selected.add(by_name[base])
            continue
        if rel.startswith("src/i18n/"):
            for k in ("test_point4_i18n_theme_dialogs.py", "test_settings_and_version.py"):
                if k in by_name:
                    selected.add(by_name[k])
            continue
        if rel == "scripts/capture_ui.py":
            if "test_mockup_capture_tool.py" in by_name:
                selected.add(by_name["test_mockup_capture_tool.py"])
            continue
        if rel.startswith("scripts/build_website_docs") or rel.startswith("docs/guide/"):
            if "test_docs_sync_builder.py" in by_name:
                selected.add(by_name["test_docs_sync_builder.py"])
            continue
        if rel.startswith("scripts/release_dashboard"):
            if "test_release_dashboard.py" in by_name:
                selected.add(by_name["test_release_dashboard.py"])
            continue
        if rel.startswith("scripts/sync_website_release"):
            if "test_website_release_sync.py" in by_name:
                selected.add(by_name["test_website_release_sync.py"])
            continue
        if rel.startswith(".github/workflows/"):
            for k in (
                "test_s6b_beta_channel_ci_intel_mac.py",
                "test_point20_installer_launchers_and_setup_cleanup.py",
                "test_point22_telemetry_support_and_ci_gate.py",
            ):
                if k in by_name:
                    selected.add(by_name[k])
            continue
        if rel == "run_tests.py":
            if "test_point22_telemetry_support_and_ci_gate.py" in by_name:
                selected.add(by_name["test_point22_telemetry_support_and_ci_gate.py"])
            continue
        if rel.endswith(".py") and (rel.startswith("src/") or rel.startswith("setupfiles/")):
            stem = os.path.splitext(base)[0]
            if stem and stem not in ("__init__", "config", "main", "main_window"):
                stems_to_scan.add(stem)

    if stems_to_scan:
        # Match tests that directly import or reference changed module stems
        for fp in all_files:
            if fp in selected:
                continue
            try:
                src_txt = open(fp, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            for stem in stems_to_scan:
                if stem in src_txt:
                    selected.add(fp)
                    break

    if not selected and any(p.startswith(("src/", "setupfiles/")) for p in changed_paths):
        for k in ("test_data_contracts.py", "test_algorithms.py", "test_settings_and_version.py"):
            if k in by_name:
                selected.add(by_name[k])

    return sorted(selected)


def _run_parallel(test_files: list[str], workers: int, verbose: bool, timeout_s: int = 120) -> int:
    if not test_files:
        print(f"No test files selected in {TESTS_DIR}")
        return 1

    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["_BW_AUTO_HEAL_ATTEMPTED"] = "1"
    env["BADWORDS_DEV"] = "1"
    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [SRC_DIR, REPO_ROOT] + ([existing_pp] if existing_pp else [])
    env["PYTHONPATH"] = os.pathsep.join(pp_parts)

    t0 = time.monotonic()
    results = []
    max_workers = max(1, min(int(workers), len(test_files)))

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(_run_module_subprocess, fp, env, timeout_s): fp for fp in test_files}
        for fut in concurrent.futures.as_completed(future_map):
            res = fut.result()
            results.append(res)
            if res.get("timed_out"):
                tag = "TOUT"
            else:
                tag = "OK  " if res["rc"] == 0 else "FAIL"
            print(f"  [{tag}] {res['name']:50s} ({res['tests_run']:2d} tests, {res['elapsed']:5.2f}s)", flush=True)
            if verbose and res["rc"] == 0:
                print(res["output"].rstrip())

    wall_elapsed = time.monotonic() - t0
    total_tests = sum(r["tests_run"] for r in results)
    failed = [r for r in results if r["rc"] != 0]

    if failed:
        print("\n" + "=" * 60)
        print(f" FAILURE DETAILS ({len(failed)} module(s) failed)")
        print("=" * 60)
        for r in sorted(failed, key=lambda x: x["name"]):
            print(f"\n--- {r['name']} (rc={r['rc']}) ---")
            print(r["output"].rstrip())

    if len(results) >= 5:
        slowest = sorted(results, key=lambda r: r["elapsed"], reverse=True)[:5]
        print("\n Slowest modules:")
        for r in slowest:
            print(f"   - {r['name']:50s} {r['elapsed']:5.2f}s ({r['tests_run']} tests)")

    print("\n" + "=" * 60)
    print(f" Modules: {len(results)} | Tests run: {total_tests} in {wall_elapsed:.2f}s ({max_workers} workers)")
    if not failed:
        print(" ALL TESTS PASSED! [OK]")
        print("=" * 60)
        return 0
    print(f" FAILED MODULES: {len(failed)} ({', '.join(r['name'] for r in failed)})")
    print("=" * 60)
    return 1


def main():
    parser = argparse.ArgumentParser(description="BadWords Automated Test Suite Runner")
    parser.add_argument("files", nargs="*", help="Optional explicit test file paths/names to run")
    parser.add_argument("--serial", action="store_true", help="Run all tests sequentially in one Python process")
    parser.add_argument("--changed", action="store_true", help="Run only tests related to currently git-modified files")
    parser.add_argument("--list", action="store_true", help="List discovered test modules and exit 0")
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, max(2, (os.cpu_count() or 4))),
        help="Number of parallel isolated test worker processes (default: min(8, cpu_count))",
    )
    parser.add_argument("--pattern", default="test_*.py", help="Filename glob pattern inside tests/ (default: test_*.py)")
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Per-module subprocess timeout in seconds (default: 120; 0 disables timeout)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Print full unittest output for passing modules too")
    args = parser.parse_args()

    all_files = sorted(glob.glob(os.path.join(TESTS_DIR, "test_*.py")))
    if args.list:
        matched = [p for p in all_files if fnmatch.fnmatch(os.path.basename(p), args.pattern)]
        for fp in matched:
            print(os.path.relpath(fp, REPO_ROOT).replace("\\", "/"))
        sys.exit(0)
    if args.files:
        selected = []
        for raw in args.files:
            p = raw if os.path.isabs(raw) else os.path.join(REPO_ROOT, raw)
            if not os.path.isfile(p):
                alt = os.path.join(TESTS_DIR, os.path.basename(raw))
                if os.path.isfile(alt):
                    p = alt
            if os.path.isfile(p):
                selected.append(os.path.abspath(p))
            else:
                print(f"Warning: test file not found: {raw}")
        test_files = sorted(set(selected))
        mode_label = f"explicit ({len(test_files)} file(s), {args.workers} workers)"
    elif args.changed:
        test_files = _discover_changed_test_files(all_files)
        if not test_files:
            print("No test modules matched current git changes. Nothing to run [OK].")
            sys.exit(0)
        mode_label = f"changed ({len(test_files)} module(s), {args.workers} workers)"
    else:
        test_files = [p for p in all_files if fnmatch.fnmatch(os.path.basename(p), args.pattern)]
        mode_label = "serial" if args.serial else f"parallel ({args.workers} workers)"

    print("=" * 60)
    print(" BadWords Automated Test Suite Runner")
    print("=" * 60)
    print(f"Python: {sys.version.split()[0]} ({sys.platform})")
    print(f"Root:   {REPO_ROOT}")
    print(f"Tests:  {TESTS_DIR}")
    print(f"Mode:   {mode_label}")
    print("=" * 60)

    if args.serial and not args.files and not args.changed:
        sys.exit(_run_serial(args.pattern))
    sys.exit(_run_parallel(test_files, args.workers, args.verbose, timeout_s=args.timeout))


if __name__ == "__main__":
    main()
