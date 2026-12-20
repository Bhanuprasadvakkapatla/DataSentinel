"""Historical profiling, evidence summaries and opt-in incident dispatch."""
from contextlib import closing
from decimal import Decimal
import http.client as http
import json
import logging
import os
from statistics import median
from urllib.parse import urlsplit

LOG = logging.getLogger(__name__)
WINDOW = 30
MIN_HISTORY = 5


def _metrics(report):
    amount = report["source_cents"]
    rows = report["source_rows"]
    return rows, amount, amount / rows if rows else 0


def detect(run, history):
    """Use the most recent comparable accepted batches, excluding the candidate."""
    baseline = []
    for old in history:
        if old.get("status") not in ("passed", "resolved"):
            continue
        if run.get("id") is not None and old.get("id") == run["id"]:
            continue
        if old.get("currency", "USD") != run.get("currency", "USD"):
            continue
        if old.get("dataset") != run.get("dataset"):
            continue
        baseline.append(_metrics(old.get("after") or old["before"]))
        if len(baseline) == WINDOW:
            break
    if len(baseline) < MIN_HISTORY:
        return []

    anomalies = []
    for label, current, values in zip(
            ("Order count", "Total value", "Mean order value"),
            _metrics(run["before"]), zip(*baseline)):
        center = median(values)
        mad = median(abs(value - center) for value in values)
        # A minimum relative shift suppresses small fluctuations on flat series.
        tolerance = max(3.5 * 1.4826 * mad, 0.20 * abs(center), 1)
        distance = abs(current - center)
        if distance <= tolerance:
            continue
        def fmt(value):
            if label == "Order count":
                return f"{value:,}"
            return f"{run.get('currency', 'USD')} {value / 100:,.2f}"

        anomalies.append(dict(
            name=label,
            detail=(f"{fmt(current)} against a median of {fmt(center)} across "
                    f"{len(values)} accepted batches. Alert threshold ±{fmt(tolerance)}."),
            severity="high" if distance > 2 * tolerance else "warning"))
    return anomalies


def _evidence(run):
    before = run["before"]
    control = run.get("control") or {}
    # Construct an explicit allowlist. Never pass samples, freeform issue messages,
    # uploaded CSV fields, SQL, dataset names or reference values to an analyst.
    return {
        "currency": run.get("currency", "USD"),
        "status": run["status"],
        "source_rows": before["source_rows"],
        "joined_rows": before["joined_rows"],
        "source_cents": before["source_cents"],
        "joined_cents": before["joined_cents"],
        "failed_checks": [c["name"] for c in before["checks"] if not c["passed"]],
        "reference_provided": bool(control.get("provided")),
        "reference_verified": bool(control.get("verified")),
        "failed_reference_checks": [c["name"] for c in control.get("checks", []) if not c["passed"]],
        "reference_total": next((int(c["expected"]) for c in control.get("checks", [])
                                 if c["name"] == "Total in minor units"), None),
        "unusual_metrics": [a["name"] for a in run.get("anomalies", [])],
        "preview_available": bool(run.get("preview")),
    }


def _summary(e):
    difference = e["joined_cents"] - e["source_cents"]
    amount = f"{e['currency']} {abs(Decimal(difference)) / 100:,.2f}"
    sentences = [f"The original join produced {e['joined_rows']:,} rows from "
                 f"{e['source_rows']:,} orders."]
    if difference:
        direction = "above" if difference > 0 else "below"
        sentences.append(f"Joined value was {amount} {direction} the input total.")
    else:
        sentences.append("Original input and joined amounts agree.")
    failures = set(e["failed_checks"])
    if e["reference_provided"] and not e["reference_verified"]:
        failed = ", ".join(e["failed_reference_checks"]) or "source comparison"
        sentences.append(f"Reference verification failed ({failed}). Compare the independent "
                         "extract with this batch before releasing any rows.")
        if "Currency" in e["failed_reference_checks"]:
            sentences.append("Separate currencies before comparing amounts.")
        elif e["reference_total"] is not None:
            gap = e["source_cents"] - e["reference_total"]
            if gap:
                relative = "above" if gap > 0 else "below"
                sentences.append(f"Input value is {e['currency']} "
                                 f"{abs(Decimal(gap)) / 100:,.2f} {relative} the reference.")
            else:
                sentences.append("Equal totals can conceal mismatched rows.")
    elif not e["reference_provided"]:
        sentences.append("No independent extract establishes input completeness.")
    else:
        sentences.append("The proposed repair matches the reference." if e["preview_available"]
                         else "The reference check passed.")
    if failures:
        sentences.append("Original check failures include " + ", ".join(sorted(failures)) + ".")
    if {"Unmatched orders", "Multiple matches"} <= failures:
        sentences.append("Missing and repeated matches can offset each other. "
                         "Check the number of matches for each order.")
    elif "Padded order keys" in failures:
        sentences.append("Inspect surrounding spaces on order keys against the customer lookup.")
    elif "Unmatched orders" in failures:
        sentences.append("Compare unmatched IDs with the customer lookup for the same period.")
    elif "Duplicate customer IDs" in failures:
        sentences.append("Distinguish exact repetitions from conflicting customer regions.")
    elif "Duplicate order IDs" in failures:
        sentences.append("Check whether an upstream batch was loaded twice.")
    if e["unusual_metrics"]:
        sentences.append("Review historical shifts in " + ", ".join(e["unusual_metrics"]) +
                         " against the reporting window.")
    sentences.append({
        "open": "Review the preview before approving replay.",
        "blocked": "Publication is blocked.",
        "resolved": "The replay passed verification.",
        "rejected": "The proposed repair was rejected.",
        "passed": "The configured publication checks passed.",
    }.get(e["status"], "Review the run status."))
    return " ".join(sentences)


def _ollama(evidence, model):
    payload = dict(model=model, stream=False,
                   prompt=("Draft a brief, tentative operator note about these original join "
                           "metrics. Suggest one manual check. Do not claim any action, "
                           "approval, monetary loss, or definite source cause. No code. "
                           + json.dumps(evidence)),
                   options={"temperature": 0, "num_predict": 240})
    with closing(http.HTTPConnection("127.0.0.1", 11434, timeout=25)) as client:
        client.request("POST", "/api/generate", json.dumps(payload),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("Model unavailable")
        text = json.loads(response.read(65536))["response"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError("No response")
        return text.strip()[:1500]


def analyze(run):
    """A local explanation is always available. Model drafts have no write path."""
    e = _evidence(run)
    result = dict(summary=_summary(e), model="Local rules")
    model = os.getenv("DS_OLLAMA_MODEL", "").strip()
    if model:
        try:
            draft = _ollama(e, model)
            result["summary"] += "\n\nAI draft for review\n" + draft
            result["model"] = f"Ollama · {model}"
        except (http.HTTPException, OSError, ValueError, TypeError, KeyError):
            result["model"] = "Local rules (model unavailable)"
    return result


def _post(url, channel, message):
    target = urlsplit(url)
    allowed = {"Slack": ("hooks.slack.com", "hooks.slack-gov.com"),
               "Teams": ("logic.azure.com", "powerplatform.com", "webhook.office.com")}
    host = target.hostname or ""
    if (target.scheme != "https" or target.username is not None or target.password is not None
            or target.port not in (None, 443) or target.fragment or not target.path.startswith("/")
            or not any(host == base or host.endswith("." + base) for base in allowed[channel])):
        raise ValueError("Unexpected webhook destination")
    path = target.path + ("?" + target.query if target.query else "")
    data = {"text": message}
    if channel == "Teams":
        data = {"type": "message", "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": {"type": "AdaptiveCard", "version": "1.2",
                        "body": [{"type": "TextBlock", "wrap": True, "text": message}]}}]}
    with closing(http.HTTPSConnection(host, timeout=4)) as client:
        client.request("POST", path, json.dumps(data), {"Content-Type": "application/json"})
        if not 200 <= client.getresponse().status < 300:
            raise ValueError("Delivery failed")


def notify(run):
    """Best effort after commit. No URLs, credentials or response bodies in logs."""
    if run["status"] not in ("open", "blocked") and not run.get("anomalies"):
        return
    message = (f"DataSentinel run {run['id']} · {run['status']} · "
               f"{run['before']['source_rows']:,} input rows · "
               f"{len(run.get('anomalies', []))} historical alerts. "
               "Review the investigation in the local console.")
    for channel in ("Slack", "Teams"):
        url = os.getenv(f"DS_{channel.upper()}_WEBHOOK", "").strip()
        if url:
            try:
                _post(url, channel, message)
            except (http.HTTPException, OSError, ValueError):
                LOG.warning("%s delivery unsuccessful for run %s", channel, run["id"])
