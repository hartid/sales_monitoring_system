"""alert-notifier: принимает webhook Alertmanager и отправляет по одному письму на каждый алерт.

Заголовок письма: цветной квадрат + название из .env (ALERT_EMAIL_TITLE):
    🟥 critical      🟨 warning      🟩 проблема решена (resolved)
Тело: Summary, Time (возникновение / разрешение), Service, Type (critical/warning), ID (fingerprint).
Все настройки - только из переменных окружения (.env).
"""
from __future__ import annotations

import html
import logging
import re
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import os
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("alert-notifier")


def _req(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name} is not set (define it in .env)") from None


SMTP_HOST, SMTP_PORT = _req("SMTP_HOST"), int(_req("SMTP_PORT"))
SMTP_SECURITY = _req("SMTP_SECURITY").lower()          # none | starttls | ssl
SMTP_USER, SMTP_PASSWORD, SMTP_FROM = _req("SMTP_USER"), _req("SMTP_PASSWORD"), _req("SMTP_FROM")
RECIPIENTS = [a.strip() for a in _req("ALERT_EMAIL_TO").split(",") if a.strip()]
TITLE = _req("ALERT_EMAIL_TITLE")
TZ = ZoneInfo(_req("TIMEZONE"))

STYLE = {  # состояние -> (квадрат, цвет, подпись)
    "critical": ("🟥", "#c62828", "ПРОБЛЕМА · critical"),
    "warning": ("🟨", "#f9a825", "ПРОБЛЕМА · warning"),
    "resolved": ("🟩", "#2e7d32", "ПРОБЛЕМА РЕШЕНА"),
}
EMAILS = Counter("alert_notifier_emails_total", "Отправленные письма", ["result", "kind"])

app = FastAPI(title="alert-notifier")


def parse_ts(value: str) -> datetime:
    """RFC3339 с наносекундами ('2026-12-20T14:00:03.123456789Z') -> datetime."""
    v = re.sub(r"(\.\d{6})\d+", r"\1", value.replace("Z", "+00:00"))
    return datetime.fromisoformat(v)


def describe(alert: dict) -> dict:
    labels, ann = alert.get("labels", {}), alert.get("annotations", {})
    resolved = alert.get("status") == "resolved"
    severity = labels.get("severity", "warning")
    kind = "resolved" if resolved else ("critical" if severity == "critical" else "warning")
    moment = parse_ts(alert["endsAt"] if resolved else alert["startsAt"]).astimezone(TZ)
    return {
        "kind": kind,
        "summary": ann.get("summary") or ann.get("description") or labels.get("alertname", "(нет описания)"),
        "time": moment.strftime("%d.%m.%Y %H:%M:%S") + f" ({TZ.key})",
        "service": labels.get("service") or labels.get("job") or labels.get("instance") or "unknown",
        "type": severity,
        "id": alert.get("fingerprint", ""),
    }


def build_message(alert: dict) -> EmailMessage:
    d = describe(alert)
    square, color, caption = STYLE[d["kind"]]
    # Time: для действующей проблемы - время возникновения, для resolved - время разрешения (см. баннер в письме)
    rows = [("Summary", d["summary"]), ("Time", d["time"]), ("Service", d["service"]),
            ("Type", d["type"]), ("ID", d["id"])]
    msg = EmailMessage()
    msg["Subject"] = f"{square} {TITLE}"
    msg["From"], msg["To"] = SMTP_FROM, ", ".join(RECIPIENTS)
    msg["Date"], msg["Message-ID"] = formatdate(localtime=True), make_msgid()
    msg.set_content(f"{square} {TITLE}\n{caption}\n\n" + "\n".join(f"{k}: {v}" for k, v in rows))
    body = "".join(
        f'<tr><td style="padding:6px 14px 6px 0;color:#666;vertical-align:top"><b>{html.escape(k)}</b></td>'
        f'<td style="padding:6px 0">{html.escape(v)}</td></tr>' for k, v in rows)
    msg.add_alternative(f"""<html><body style="font-family:Arial,sans-serif;max-width:640px">
<div style="background:{color};color:#fff;padding:14px 18px;border-radius:6px 6px 0 0;font-size:18px">
  {square}&nbsp; {html.escape(TITLE)}</div>
<div style="border:1px solid #ddd;border-top:0;padding:16px 18px;border-radius:0 0 6px 6px">
  <div style="font-weight:bold;color:{color};margin-bottom:10px">{html.escape(caption)}</div>
  <table style="border-collapse:collapse">{body}</table></div></body></html>""", subtype="html")
    return msg


def send(msg: EmailMessage) -> None:
    ctx = ssl.create_default_context()
    smtp = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15, context=ctx) if SMTP_SECURITY == "ssl" \
        else smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15)
    with smtp:
        if SMTP_SECURITY == "starttls":
            smtp.starttls(context=ctx)
        if SMTP_USER:
            smtp.login(SMTP_USER, SMTP_PASSWORD)
        smtp.send_message(msg, to_addrs=RECIPIENTS)


@app.post("/webhook")
async def webhook(request: Request):
    payload = await request.json()
    failed = 0
    for alert in payload.get("alerts", []):
        try:
            msg = build_message(alert)
            send(msg)
            EMAILS.labels("sent", describe(alert)["kind"]).inc()
            log.info("sent: %s [%s]", msg["Subject"], alert.get("labels", {}).get("alertname"))
        except Exception:  # noqa: BLE001
            failed += 1
            EMAILS.labels("failed", "unknown").inc()
            log.exception("failed to send alert email")
    if failed:  # Alertmanager повторит доставку
        raise HTTPException(502, f"{failed} email(s) failed")
    return {"sent": len(payload.get("alerts", []))}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
