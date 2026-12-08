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
    python3 run_tests.py                 # Parallel (default)
    python3 run_tests.py --workers 4     # Limit worker processes
    python3 run_tests.py --serial        # Single-process unittest run
    python3 run_tests.py --pattern "test_e*.py"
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


def _run_module_subprocess(test_path: str, env: dict) -> dict:
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "-v", test_path],
        cwd=REPO_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.monotonic() - t0
    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    m = _RAN_RE.search(combined)
    tests_run = int(m.group(1)) if m else 0
    return {
        "name": os.path.basename(test_path),
        "path": test_path,
        "rc": proc.returncode,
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


def _run_parallel(pattern: str, workers: int, verbose: bool) -> int:
    all_files = sorted(glob.glob(os.path.join(TESTS_DIR, "test_*.py")))
    test_files = [p for p in all_files if fnmatch.fnmatch(os.path.basename(p), pattern)]
    if not test_files:
        print(f"No test files matched pattern {pattern!r} in {TESTS_DIR}")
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
        future_map = {pool.submit(_run_module_subprocess, fp, env): fp for fp in test_files}
        for fut in concurrent.futures.as_completed(future_map):
            res = fut.result()
            results.append(res)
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
    parser.add_argument("--serial", action="store_true", help="Run all tests sequentially in one Python process")
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, max(2, (os.cpu_count() or 4))),
        help="Number of parallel isolated test worker processes (default: min(8, cpu_count))",
    )
    parser.add_argument("--pattern", default="test_*.py", help="Filename glob pattern inside tests/ (default: test_*.py)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print full unittest output for passing modules too")
    args = parser.parse_args()

    print("=" * 60)
    print(" BadWords Automated Test Suite Runner")
    print("=" * 60)
    print(f"Python: {sys.version.split()[0]} ({sys.platform})")
    print(f"Root:   {REPO_ROOT}")
    print(f"Tests:  {TESTS_DIR}")
    print(f"Mode:   {'serial' if args.serial else f'parallel ({args.workers} workers)'}")
    print("=" * 60)

    if args.serial:
        sys.exit(_run_serial(args.pattern))
    sys.exit(_run_parallel(args.pattern, args.workers, args.verbose))


if __name__ == "__main__":
    main()
