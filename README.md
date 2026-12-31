# Cost Indicatior

**Azure Spending Investigator** is a private dashboard and Python CLI for tracking Microsoft Foundry costs in rupees. It answers two questions. How much did spending change, and what should I check first?

Python calculates the totals. GPT-5 mini can suggest a follow-up check on request. The dashboard works without a model call, and the CLI demo runs entirely offline.

## Try it locally

Clone the repository and run these commands from its root with Python 3.13. The demo and tests use only the standard library.

```sh
python agent.py --days 7
python -m unittest -v
```

The [fictional sample](samples/costs.csv) produces this report.

```text
Azure spending

2026-12-01 to 2026-12-07   ₹3.00
2026-12-08 to 2026-12-14   ₹7.50
Net change                 ₹+4.50

Largest change
  study-agent   ₹+4.50
```

The **150% increase** comes from dividing ₹4.50 by the earlier ₹3.00. The report identifies the resource behind the increase. To investigate why, check input and output token counts for both periods.

## Analyze a local export

```sh
python agent.py --csv ../private/costs.csv --summary
python agent.py --csv ../private/costs.csv --days 7 --details
```

Use a UTF-8 CSV with the sample headers, ISO dates and INR amounts. The parser also accepts common Azure Cost Details column names. Keep real exports outside the repository. The CLI rejects custom CSVs in live mode.

The comparison uses two adjacent windows of 1–31 days ending on the latest recorded date. It ranks resources by absolute change and preserves ties. A missing date means no billing row was available. Check coverage before interpreting a change. For short reports, use `--summary`.

## How the dashboard works

| Component | Responsibility |
| --- | --- |
| [web.py](web.py) | FastAPI verifies the Entra tenant and owner, then serves a 30-minute session. |
| [billing.py](billing.py) | Managed identity queries Azure Cost Management for daily, month-to-date pre-tax charges for one Foundry resource. |
| [costs.py](costs.py) | Decimal arithmetic totals charges and compares equal periods of up to seven days. |
| [dashboard.html](dashboard.html) | Shows model totals, the latest billing date, refresh time and an optional AI explanation. |
| [agent.py](agent.py) | Runs the offline CLI and optional Foundry function calls. |

Opening the dashboard triggers a refresh when the two-minute cache expires. If Azure fails, the dashboard labels the last successful result as stale when available. Billing data can lag behind usage. The dashboard groups recognized GPT-5 mini and GPT-4.1 meters by name and puts remaining meters under **Other**.

Selecting the explanation button sends only model labels and month-to-date totals to Foundry. A failed explanation leaves the figures visible.

## Optional Foundry CLI

Install dependencies in a virtual environment with `python -m pip install -r requirements.txt`. Set these variables locally or in a private, ignored `.env` file.

| Variable | Value |
| --- | --- |
| `AZURE_TENANT_ID` | Entra tenant ID |
| `AZURE_OPENAI_ENDPOINT` | Foundry endpoint such as `https://<resource>.openai.azure.com/openai/v1/` |

Deploy a model named `gpt-5-mini` and grant your sign-in **Cognitive Services OpenAI User** on the resource. The live command opens a browser for authentication and can incur model charges.

```sh
python agent.py --live --ask "Which resource changed most over the last seven days?"
python agent.py --forecast 100
```

The first model call requests a Python function. The CLI validates the request, calculates the result and sends that evidence back for a short explanation. After a completed comparison, the offline forecast uses local token counts to estimate a range for future runs. Its illustrative rates are ₹25 per million input tokens and ₹200 per million output tokens. Update them for your deployment.

## Deploy a private dashboard

1. Create a Linux Azure App Service with Python 3.13, HTTPS only and one worker. The project targets the F1 tier. Enable system-assigned managed identity.
2. Grant the identity **Cost Management Reader** on the resource group and **Cognitive Services OpenAI User** on the Foundry resource.
3. Register a single-tenant Entra web application with the exact redirect URI `https://<app-host>/callback`.
4. Configure the two Foundry CLI variables above and the following App Service settings. Keep the client secret in Azure.

| Setting | Value |
| --- | --- |
| `APP_ORIGIN` | HTTPS origin without a trailing slash |
| `OWNER_ID` | Owner's Entra user object ID |
| `AZURE_CLIENT_ID` | App registration client ID |
| `MICROSOFT_PROVIDER_AUTHENTICATION_SECRET` | App registration client secret value |
| `FOUNDRY_RESOURCE_ID` | Full Azure resource ID including the resource group |
| `SCM_DO_BUILD_DURING_DEPLOYMENT` | `true` for ZIP deployment |

Deploy the Python modules, HTML template and requirements file at the package root. Set the startup command to

```sh
python -m uvicorn web:app --host 0.0.0.0 --port 8000 --no-access-log
```

Verify that a signed-out visit redirects to sign-in and that only the owner can view the report. Compare the total with Azure Cost Management using the same resource, period and currency. For an access error, check the managed identity's role assignments and resource scope.

## Limits

Sessions and cached results live in memory. Restarting the worker requires a new sign-in. Multiple workers would need shared session and cache storage.

The dashboard reserves up to 20 explanation attempts in persistent App Service storage. The CLI reserves ₹2 per live run against a local ₹90 trial allowance. These controls track attempts and estimates. Azure billing remains authoritative.
