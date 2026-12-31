import json
import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent import invoke, run_forecast, tool
from costs import compare, forecast, parse_row, read_costs, report_summary


class ProjectTests(unittest.TestCase):
    def test_weekly_change(self):
        result = compare(read_costs())
        self.assertEqual(result["previous"], 3)
        self.assertEqual(result["current"], Decimal("7.50"))
        self.assertEqual(result["by_resource"]["study-agent"], Decimal("4.50"))
        self.assertEqual(result["by_resource"]["lab-storage"], 0)

    def test_missing_date(self):
        self.assertEqual(compare(read_costs()[0:1] + read_costs()[2:])["days_without_rows"],
                         ["2026-12-02"])

    def test_short_report(self):
        with self.assertRaises(ValueError):
            compare(read_costs()[-7:])

    def test_estimate_range(self):
        result = forecast(100, [(1000, 100), (2000, 200)], Decimal(25), Decimal(200))
        self.assertEqual(result["low_inr"], Decimal("4.50"))
        self.assertEqual(result["high_inr"], Decimal("9.00"))

    def test_azure_export_credit(self):
        row = parse_row({"Date": "2026-12-01", "ResourceId": "agent", "MeterCategory": "AI",
                         "CostInBillingCurrency": "-0.125", "BillingCurrencyCode": "INR"})
        self.assertEqual(row, (date(2026, 12, 1), "agent", "AI", Decimal("-0.125")))
        self.assertEqual(report_summary([row])["total"], Decimal("-0.125"))

    def test_currency_and_invalid_amounts(self):
        row = {"Date": "2026-12-01", "Resource": "agent", "Cost": "1", "Currency": "INR"}
        for change in [{"Currency": "USD"}, {"Cost": "NaN"}, {"Cost": "oops"}, {"Date": "unknown"}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_row({**row, **change})

    def test_offsetting_changes(self):
        rows = [(date(2026, 12, 1), "a", "AI", Decimal("2")),
                (date(2026, 12, 2), "b", "AI", Decimal("2"))]
        result = compare(rows, 1)
        self.assertEqual(result["change"], 0)
        self.assertEqual(result["largest_changes"], ["a", "b"])
        self.assertEqual(result["by_resource"], {"a": -2, "b": 2})

    def test_forecast_excludes_incomplete_and_unrelated_calls(self):
        sample = {"input": 1000, "output": 100}
        events = [{"tool": "compare_spending"}, sample, {"tool": "reconcile_invoice"},
                  sample, sample, {"tool": "compare_spending"}, sample, sample]
        with patch("agent.history", return_value=events):
            result = run_forecast(100)
        self.assertEqual(result["sample_count"], 1)
        self.assertEqual(result["low_inr"], Decimal("9"))

    def test_budget_stops_before_cloud_call(self):
        client = Mock()
        with patch("agent.history", return_value=[{"reserved_inr": 90}]):
            with self.assertRaises(RuntimeError):
                invoke(client, "Compare costs", tool("compare_spending", "Compare", "days", 31), compare)
        client.responses.create.assert_not_called()

    def test_tool_result_is_returned_to_correct_call(self):
        client = Mock()
        call = SimpleNamespace(type="function_call", name="compare_spending",
                               arguments='{"days": 7}', call_id="test-call")
        client.responses.create.side_effect = [
            SimpleNamespace(output=[call]), SimpleNamespace(status="completed", output_text="Done")]
        with patch("agent.history", return_value=[]), patch("agent.record"), patch("agent.log_usage"):
            result = invoke(client, "Compare", tool("compare_spending", "Compare", "days", 31),
                            lambda days: compare(read_costs(), days))
        self.assertIn("AI insight\nDone", result)
        self.assertIn("study-agent", result)
        returned = client.responses.create.call_args.kwargs["input"][-1]
        self.assertEqual(returned["call_id"], "test-call")
        self.assertEqual(json.loads(returned["output"])["change"], "4.50")
