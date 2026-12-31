"""Read daily model charges from Azure Cost Management."""
from datetime import datetime, timezone
from decimal import Decimal
import os

import requests


def fetch_costs(credential, today=None):
    today = today or datetime.now(timezone.utc).date()
    resource = os.environ["FOUNDRY_RESOURCE_ID"]
    group = resource.split("/providers/", 1)[0]
    url = f"https://management.azure.com{group}/providers/Microsoft.CostManagement/query"
    query = {
        "type": "ActualCost", "timeframe": "Custom",
        "timePeriod": {"from": f"{today.replace(day=1)}T00:00:00Z", "to": f"{today}T23:59:59Z"},
        "dataset": {
            "granularity": "Daily",
            "aggregation": {"totalCost": {"name": "PreTaxCost", "function": "Sum"}},
            "filter": {"dimensions": {"name": "ResourceId", "operator": "In", "values": [resource]}},
            "grouping": [{"type": "Dimension", "name": "Meter"}],
        },
    }
    token = credential.get_token("https://management.azure.com/.default")
    response = requests.post(url, params={"api-version": "2025-03-01"}, json=query,
                             headers={"Authorization": f"Bearer {token.token}"}, timeout=20)
    if response.status_code == 204:
        return []
    response.raise_for_status()
    result = response.json(parse_float=Decimal)["properties"]
    if result.get("nextLink"):
        raise ValueError("The cost report was truncated.")
    columns = [c["name"] for c in result["columns"]]
    rows = []
    for values in result["rows"]:
        entry = dict(zip(columns, values, strict=True))
        if entry["Currency"] != "INR":
            raise ValueError("Expected INR billing data.")
        day = datetime.strptime(str(entry["UsageDate"]), "%Y%m%d").date()
        meter = entry["Meter"].lower()
        model = "Other"
        if "gpt 5 mini" in meter:
            model = "GPT-5 mini"
        elif "gpt 4.1" in meter:
            model = "GPT-4.1"
        rows.append((day, model, "Foundry Models", Decimal(entry["PreTaxCost"])))
    return rows
