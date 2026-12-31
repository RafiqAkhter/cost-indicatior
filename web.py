"""Private dashboard with Microsoft Entra sign-in."""
import os
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs

import msal
from azure.identity import ManagedIdentityCredential, get_bearer_token_provider
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from openai import OpenAI
from requests import RequestException

from billing import fetch_costs
from costs import compare, totals

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
identity = ManagedIdentityCredential()
page = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
sessions = {}
pending = {}
cookie = "__Host-cost-session"
cost_lock = Lock()
cached_costs = None


def current_costs(now):
    """Reuse recent results and retain the last successful refresh during outages."""
    global cached_costs
    with cost_lock:
        if cached_costs and cached_costs[0].date() != now.date():
            cached_costs = None
        if cached_costs and (now - cached_costs[0]).total_seconds() < 120:
            return *cached_costs, False
        try:
            rows = fetch_costs(identity, now.date())
        except (RequestException, ValueError, KeyError, RuntimeError):
            if cached_costs:
                return *cached_costs, True
            raise
        cached_costs = (now, rows)
        return now, rows, False


def login_client():
    return msal.ConfidentialClientApplication(
        os.environ["AZURE_CLIENT_ID"],
        authority="https://login.microsoftonline.com/" + os.environ["AZURE_TENANT_ID"],
        client_credential=os.environ["MICROSOFT_PROVIDER_AUTHENTICATION_SECRET"],
    )


@app.get("/login")
def login():
    flow = login_client().initiate_auth_code_flow(
        scopes=[], redirect_uri=os.environ["APP_ORIGIN"] + "/callback",
        response_mode="query",
    )
    key = token_urlsafe(32)
    pending[key] = (monotonic() + 300, flow)
    response = RedirectResponse(flow["auth_uri"], status_code=303)
    response.set_cookie(cookie, key, max_age=300, secure=True, httponly=True, samesite="lax")
    return response


@app.get("/callback")
def callback(request: Request):
    entry = pending.pop(request.cookies.get(cookie), None)
    if not entry or entry[0] < monotonic():
        return HTMLResponse('Sign-in expired. <a href="/login">Try again</a>', 403)
    try:
        result = login_client().acquire_token_by_auth_code_flow(entry[1], dict(request.query_params))
    except ValueError:
        return PlainTextResponse("Invalid sign-in response.", 403)
    claims = result.get("id_token_claims", {})
    if claims.get("tid") != os.environ["AZURE_TENANT_ID"] or claims.get("oid") != os.environ["OWNER_ID"]:
        return HTMLResponse('Sign-in denied. <a href="/login">Try again</a>', 403)
    key = token_urlsafe(32)
    sessions[key] = monotonic() + 1800
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(cookie, key, max_age=1800, secure=True, httponly=True, samesite="lax")
    return response


@app.get("/logout")
def logout(request: Request):
    sessions.pop(request.cookies.get(cookie), None)
    response = HTMLResponse('Signed out. <a href="/login">Sign in</a>')
    response.delete_cookie(cookie, secure=True, httponly=True, samesite="lax")
    return response


@app.middleware("http")
async def owner_only(request: Request, call_next):
    now = monotonic()
    for store in (sessions, pending):
        for key, value in list(store.items()):
            expiry = value[0] if store is pending else value
            if expiry <= now:
                store.pop(key, None)
    if request.url.path not in ("/login", "/callback", "/logout"):
        if sessions.get(request.cookies.get(cookie), 0) <= now:
            if request.method == "GET" and request.url.path == "/":
                return RedirectResponse("/login", status_code=303)
            return PlainTextResponse("Sign in required.", 401)
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin not in (None, "null", os.getenv("APP_ORIGIN")):
            return PlainTextResponse("Invalid origin.", 403)
        session = request.cookies.get(cookie, "")
        body = await request.body()
        if len(body) > 256 or not session:
            return PlainTextResponse("Invalid request.", 403)
        token = parse_qs(body).get(b"csrf", [b""])[0]
        if not compare_digest(token, sha256(session.encode()).hexdigest().encode()):
            return PlainTextResponse("Refresh the dashboard and try again.", 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def explain(amounts):
    # One worker, persistent App Service storage. Failed calls also consume an allowance.
    folder = Path(os.environ["HOME"]) / "data" / "spending"
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(20):
        try:
            (folder / f"run-{number}").touch(exist_ok=False)
            break
        except FileExistsError:
            continue
    else:
        return "The trial limit of 20 explanations has been reached."
    token = get_bearer_token_provider(identity, "https://ai.azure.com/.default")
    client = OpenAI(base_url=os.environ["AZURE_OPENAI_ENDPOINT"], api_key=token,
                    timeout=25, max_retries=0)
    result = client.responses.create(
        model="gpt-5-mini", store=False, max_output_tokens=250, reasoning={"effort": "minimal"},
        instructions="In one short sentence suggest a check for the largest cost. Do not assume a cause.",
        input="Month-to-date model costs in INR. " + str(dict(amounts)),
    )
    return result.output_text or "No explanation available."


@app.get("/", response_class=HTMLResponse)
@app.post("/explain", response_class=HTMLResponse)
def dashboard(request: Request):
    now = datetime.now(timezone.utc)
    try:
        refreshed, rows, stale = current_costs(now)
    except (RequestException, ValueError, KeyError, RuntimeError) as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        reason = f"HTTP {status}" if status else type(error).__name__
        return HTMLResponse(f'Azure costs are temporarily unavailable ({reason}). <a href="/">Retry</a>', 503)
    if not rows:
        return HTMLResponse("No charges reported for this month. <a href='/'>Refresh</a>")
    amounts = totals(rows, now.date().replace(day=1), now.date(), 1)
    total = sum(amounts.values(), Decimal(0))
    latest = max(row[0] for row in rows)
    span = (latest - min(row[0] for row in rows)).days + 1
    comparison = "More billing history is needed for a comparison."
    if span >= 2:
        days = min(7, span // 2)
        change = compare(rows, days)
        comparison = (f"{days} days ending {latest:%d %b} versus the preceding "
                      f"{days} days: ₹{change['change']:+,.2f}.")
        if change["days_without_rows"]:
            comparison += f" {len(change['days_without_rows'])} days had no billing rows."
    details = "".join(f"<tr><td>{escape(name)}</td><td>₹{amount:,.2f}</td></tr>"
                      for name, amount in amounts.most_common())
    insight = ""
    if stale:
        insight = "Azure could not refresh the report. Showing the last successful result."
    elif request.method == "POST":
        try:
            insight = escape(explain(amounts))
        except Exception:
            insight = "The AI explanation is unavailable. Your spending figures are shown above."
    csrf = sha256(request.cookies[cookie].encode()).hexdigest()
    return HTMLResponse(page.format(csrf=csrf, month=now.strftime("%B %Y"), total=f"{total:,.2f}",
                                    latest=latest.strftime("%d %b %Y"), refreshed=refreshed.strftime("%d %b %H:%M UTC"),
                                    details=details, comparison=comparison, insight=insight))
