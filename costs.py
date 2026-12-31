"""Local calculations for the Azure Spending Investigator."""
import csv
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

SAMPLE = Path(__file__).parent / "samples" / "costs.csv"


def parse_row(row):
    """Accept the compact demo format and Azure Cost Details exports."""
    currency = row.get("Currency") or row.get("BillingCurrency") or row.get("BillingCurrencyCode")
    if not currency or currency.strip().upper() != "INR":
        raise ValueError("Expected one currency, INR.")
    resource = row.get("Resource") or row.get("ResourceId") or row.get("ResourceName")
    service = row.get("Service") or row.get("ServiceName") or row.get("MeterCategory")
    if not resource and not service:
        raise ValueError("Missing resource and service.")
    amount = row.get("CostInBillingCurrency") or row.get("Cost")
    if not amount:
        raise ValueError("Missing cost in billing currency.")
    try:
        cost = Decimal(amount)
        day = date.fromisoformat(row["Date"].strip())
    except (InvalidOperation, KeyError, AttributeError, ValueError) as error:
        raise ValueError("Expected an ISO date and numeric cost.") from error
    if not cost.is_finite():
        raise ValueError("Invalid cost.")
    return day, resource or "(unassigned)", service or "(unclassified)", cost


def read_costs(path=SAMPLE):
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as file:
        for number, row in enumerate(csv.DictReader(file), start=2):
            try:
                rows.append(parse_row(row))
            except ValueError as error:
                raise ValueError(f"CSV row {number}: {error}") from error
    if not rows:
        raise ValueError("The report is empty.")
    return rows


def totals(rows, start, end, field):
    amounts = Counter()
    for row in rows:
        if start <= row[0] <= end:
            amounts[row[field]] += row[3]
    return amounts


def compare(rows, days=7):
    if not 1 <= days <= 31:
        raise ValueError("Choose 1 to 31 days.")
    end = max(row[0] for row in rows)
    start = end - timedelta(days=days - 1)
    earlier = start - timedelta(days=days)
    if min(row[0] for row in rows) > earlier:
        raise ValueError("Insufficient history for both periods.")
    observed = {row[0] for row in rows}
    missing = [str(earlier + timedelta(days=i)) for i in range(days * 2)
               if earlier + timedelta(days=i) not in observed]
    before = totals(rows, earlier, start - timedelta(days=1), 1)
    after = totals(rows, start, end, 1)
    changes = {name: after[name] - before[name] for name in sorted(before.keys() | after.keys())}
    ranked = sorted(changes.items(), key=lambda item: abs(item[1]), reverse=True)
    largest_delta = abs(ranked[0][1]) if ranked else 0
    largest = [name for name, delta in ranked if delta and abs(delta) == largest_delta]
    return {
        "currency": "INR", "first_day": str(earlier), "current_start": str(start),
        "latest_record": str(end), "days_without_rows": missing,
        "previous": sum(before.values()), "current": sum(after.values()),
        "change": sum(changes.values()), "by_resource": dict(ranked),
        "largest_changes": largest, "coverage": "partial" if missing else "all dates represented",
        "current_by_service": dict(totals(rows, start, end, 2)),
    }


def report_summary(rows):
    return {"currency": "INR", "first_record": str(min(row[0] for row in rows)),
            "latest_record": str(max(row[0] for row in rows)),
            "total": sum(row[3] for row in rows), "rows": len(rows)}


def forecast(runs, samples, input_rate, output_rate):
    """Rates are INR per million tokens. Samples are (input, output) pairs."""
    if not 1 <= runs <= 10000 or not samples or min(input_rate, output_rate) < 0:
        raise ValueError("Supply positive runs, samples, and nonnegative rates.")
    if any(min(pair) < 0 for pair in samples):
        raise ValueError("Token counts must be nonnegative.")
    estimates = [runs * (i * input_rate + o * output_rate) / Decimal(1_000_000)
                 for i, o in samples]
    return {"runs": runs, "sample_count": len(samples), "low_inr": min(estimates),
            "high_inr": max(estimates), "input_rate": input_rate, "output_rate": output_rate}


if __name__ == "__main__":
    import json
    print(json.dumps(compare(read_costs()), default=str, indent=2))
