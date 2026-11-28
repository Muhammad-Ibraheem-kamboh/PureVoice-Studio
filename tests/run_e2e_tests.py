#!/usr/bin/env python3
"""Unified E2E Test Runner for PureVoice Studio.

Supports tier filtering (--tier 1, --tier 2, --tier 3, --tier 4, or all),
provides clean formatted summary reports, and exits with code 0 on all pass.
"""
import os
import sys
import time
import argparse
import unittest
from pathlib import Path

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TIER_MODULES = {
    1: "tests.test_tier1_features",
    2: "tests.test_tier2_boundaries",
    3: "tests.test_tier3_interactions",
    4: "tests.test_tier4_workloads",
}


class TierTestResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity):
        super().__init__(stream, descriptions, verbosity)
        self.test_records = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.test_records.append((test.id(), "PASS", ""))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.test_records.append((test.id(), "SKIP", reason))

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.test_records.append((test.id(), "FAIL", str(err[1])))

    def addError(self, test, err):
        super().addError(test, err)
        self.test_records.append((test.id(), "ERROR", str(err[1])))


def run_tests(tier=None, verbosity=2) -> bool:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()

    selected_tiers = [tier] if tier in (1, 2, 3, 4) else [1, 2, 3, 4]

    print("=" * 80)
    print(" PUREVOICE STUDIO - E2E DUAL-TRACK TEST SUITE")
    print(f" Target Tiers: {selected_tiers}")
    print("=" * 80)

    for t in selected_tiers:
        module_name = TIER_MODULES.get(t)
        if module_name:
            try:
                mod_suite = loader.loadTestsFromName(module_name)
                suite.addTest(mod_suite)
            except Exception as e:
                print(f"[!] Warning: Could not load {module_name}: {e}")

    runner = unittest.TextTestRunner(verbosity=verbosity, resultclass=TierTestResult)
    start_time = time.time()
    result = runner.run(suite)
    elapsed = time.time() - start_time

    # Print summary table
    print("\n" + "=" * 80)
    print("                     E2E TEST EXECUTION SUMMARY")
    print("=" * 80)
    print(f"{'Status':<8} | {'Test ID':<50} | {'Details'}")
    print("-" * 80)

    for test_id, status, details in getattr(result, "test_records", []):
        short_id = test_id.split(".")[-1]
        parent = test_id.split(".")[-2] if len(test_id.split(".")) > 1 else ""
        display_name = f"{parent}.{short_id}"
        details_preview = details.strip().split("\n")[0][:25] if details else ""
        print(f"{status:<8} | {display_name:<50} | {details_preview}")

    total_run = result.testsRun
    failures = len(result.failures)
    errors = len(result.errors)
    skipped = len(result.skipped)
    passed = total_run - failures - errors

    print("-" * 80)
    print(f"Total: {total_run} | Passed: {passed} | Skipped: {skipped} | Failed: {failures} | Errors: {errors}")
    print(f"Elapsed Time: {elapsed:.2f} seconds")
    print("=" * 80)

    if failures == 0 and errors == 0:
        print("[SUCCESS] ALL RUNNING TESTS COMPLETED CLEANLY WITH EXIT CODE 0.")
        return True
    else:
        print(f"[FAILURE] {failures + errors} TEST(S) FAILED.")
        return False


def main():
    parser = argparse.ArgumentParser(description="PureVoice Studio E2E Test Runner")
    parser.add_argument("--tier", type=str, default="all",
                        choices=["1", "2", "3", "4", "all"],
                        help="Filter by tier (1, 2, 3, 4, or all)")
    parser.add_argument("-v", "--verbose", action="store_true", default=True,
                        help="Verbose output")

    args = parser.parse_args()
    tier_val = int(args.tier) if args.tier.isdigit() else None

    success = run_tests(tier=tier_val, verbosity=2 if args.verbose else 1)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
