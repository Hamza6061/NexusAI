"""Test benchmark fixtures, report integrity and nonzero regression exit."""

import io
import json
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import patch

from nexusai.agent_evaluation import (
    BenchmarkCase,
    Counts,
    EvaluationMismatch,
    benchmark_cases,
    evaluate,
    main,
    report,
)


class AgentEvaluationTests(TestCase):
    def test_offline_benchmark_and_report(self):
        cases = benchmark_cases()
        self.assertEqual(len(cases), 25)
        self.assertEqual(len({case.case_id for case in cases}), len(cases))
        with patch(
            "socket.socket.connect", side_effect=AssertionError("Network forbidden")
        ):
            results = evaluate(cases)
        failures = [result for result in results if not result.passed]
        self.assertEqual(failures, [])
        summary = report(results)
        self.assertEqual(summary["passed"], len(cases))
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["pass_rate"], 1.0)
        self.assertEqual(summary["paid_model_calls"], 0)
        self.assertEqual(summary["external_model_cost_usd"], 0)
        self.assertFalse(summary["model_quality_evaluated"])
        self.assertEqual(summary["simulated_model_calls"], 28)
        self.assertEqual(
            sum(row["total"] for row in summary["categories"].values()), len(cases)
        )
        serialized = json.dumps(summary, allow_nan=False)
        self.assertIn("transactional-quota", serialized)
        self.assertTrue(all(result.elapsed_ms >= 0 for result in results))

    def test_failure_does_not_stop_remaining_cases(self):
        def mismatch():
            raise EvaluationMismatch("Fixture mismatch.")

        def unexpected():
            raise RuntimeError("PRIVATE_DATA_MUST_NOT_BE_REPORTED")

        cases = (
            BenchmarkCase("mismatch", "routing", mismatch),
            BenchmarkCase("unexpected", "execution", unexpected),
            BenchmarkCase("success", "routing", Counts),
        )
        results = evaluate(cases)
        self.assertEqual([result.passed for result in results], [False, False, True])
        summary = report(results)
        self.assertEqual(summary["failed"], 2)
        self.assertAlmostEqual(summary["pass_rate"], 1 / 3)
        self.assertNotIn("PRIVATE_DATA_MUST_NOT_BE_REPORTED", json.dumps(summary))
        self.assertEqual(results[0].failure, "Fixture mismatch.")
        self.assertEqual(results[1].failure, "RuntimeError")
        with patch("nexusai.agent_evaluation.benchmark_cases", return_value=cases):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--json"]), 1)
            self.assertEqual(json.loads(output.getvalue())["failed"], 2)

    def test_cli_success_json_and_empty_suite(self):
        cases = (BenchmarkCase("success", "routing", Counts),)
        with patch("nexusai.agent_evaluation.benchmark_cases", return_value=cases):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--json"]), 0)
            self.assertEqual(json.loads(output.getvalue())["passed"], 1)
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main([]), 0)
            self.assertIn("Offline fixtures: 1/1 passed", output.getvalue())
        with patch("nexusai.agent_evaluation.benchmark_cases", return_value=()):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main([]), 1)
        self.assertEqual(report(())["pass_rate"], 0)
