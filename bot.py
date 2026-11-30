import os
import hmac
import html
import logging
import smtplib
import threading
import time as _time
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, urlencode
from zoneinfo import ZoneInfo
import db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ── Config ─────────────────────────────────────────────────────────────────────
FRIEND       = os.environ.get("FRIEND_NAME") or os.environ.get("FRIEND_1_NAME") or "Fran"
FORM_TOKEN   = os.environ["FORM_TOKEN"]          # secret in the form link
BASE_URL     = os.environ.get("BASE_URL", "https://carcostbot.fly.dev").rstrip("/")
SMTP_HOST    = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT    = int(os.environ.get("SMTP_PORT", 465))
SMTP_USER    = os.environ["SMTP_USER"]
SMTP_PASS    = os.environ["SMTP_PASS"]
EMAIL_TO     = os.environ.get("EMAIL_TO") or SMTP_USER
EMAIL_FROM   = os.environ.get("EMAIL_FROM") or SMTP_USER
PAYMENT_LINK = os.environ.get("PAYMENT_LINK", "")
TZ           = ZoneInfo(os.environ.get("TIMEZONE", "Europe/London"))
PORT         = int(os.environ.get("PORT", 8080))
SEND_WEEKDAY = 5   # Saturday
SEND_HOUR    = 9   # 9am


# ── Helpers ────────────────────────────────────────────────────────────────────
def fmt(v):  return f"£{v:.2f}"
def esc(s):  return html.escape(str(s))

def pay_link(amount):
    return (f"\n💸 Pay here: {PAYMENT_LINK} (send {fmt(amount)})"
            if PAYMENT_LINK else f"\n💸 Please send me {fmt(amount)}")

def today() -> date:
    return datetime.now(TZ).date()

def current_monday() -> str:
    t = today()
    return (t - timedelta(days=t.weekday())).isoformat()

def week_days(monday: str):
    mon = date.fromisoformat(monday)
    return [(mon + timedelta(days=i)).isoformat() for i in range(7)]

def valid_monday(s: str):
    try:
        d = date.fromisoformat(s)
    except ValueError:
        return None
    return s if d.weekday() == 0 else None

def is_weekend(day: str) -> bool:
    return date.fromisoformat(day).weekday() >= 5

def day_label(day: str) -> str:
    return date.fromisoformat(day).strftime("%a %-d %b")

def week_label(monday: str) -> str:
    return date.fromisoformat(monday).strftime("%-d %b")

def link(path: str) -> str:
    return f"{BASE_URL}{path}?{urlencode({'t': FORM_TOKEN})}"

def trip_label(r) -> str:
    if r["there"] and r["back"]: return f"{FRIEND} there + back"
    if r["there"]:               return f"{FRIEND} there"
    if r["back"]:                return f"{FRIEND} back"
    return "alone"


# ── Email ──────────────────────────────────────────────────────────────────────
def send_email(subject: str, text: str, html_body: str):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"]    = EMAIL_FROM
    msg["To"]      = EMAIL_TO
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    if SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30) as s:
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as s:
            s.starttls()
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)


def ask_question() -> str:
    return (f"Which days did {FRIEND} come there / back this week, "
            f"and did you drive alone any other days?")


def send_ask_email(monday: str):
    url = link(f"/week/{monday}")
    send_email(
        subject=f"🚗 Car costs — w/c {week_label(monday)}",
        text=f"{ask_question()}\n\nFill it in: {url}\n",
        html_body=page(
            f"w/c {week_label(monday)}",
            f"<p>{esc(ask_question())}</p>"
            f"<p><a class='btn' href='{esc(url)}'>Fill in this week →</a></p>",
        ),
    )
    logger.info(f"Ask email sent for w/c {monday}")


def fran_message(b) -> str:
    return (f"Hey {FRIEND}! 🚗\n\nThis week's lift costs — you owe {fmt(b['fran'])}."
            f"{pay_link(b['fran'])}\n\nThanks! 😊")


def cap_note(b) -> str:
    if b["park_raw"] > b["park_capped"]:
        return (f"Parking {fmt(b['park_raw'])} → capped at {fmt(b['park_capped'])}, "
                f"split evenly over {b['days_parked']} days")
    return f"Parking {fmt(b['park_raw'])} (under the {fmt(db.WEEKLY_CAP)} weekly cap)"


def breakdown_lines(b):
    lines = []
    for r in b["rows"]:
        if not r["drove"]:
            continue
        park = f"park {fmt(r['parking'])}" if r["parking_raw"] else "no parking"
        lines.append(f"{day_label(r['date'])}: {trip_label(r)} — petrol {fmt(r['petrol'])}"
                     f" + {park} → {FRIEND} {fmt(r['fran_owes'])}")
    return lines


def send_summary_email(monday: str, b):
    lines = breakdown_lines(b) or ["No driving logged"]
    msg   = fran_message(b)
    text  = (f"{FRIEND} owes {fmt(b['fran'])} (petrol {fmt(b['fran_pet'])} + parking {fmt(b['fran_park'])})\n\n"
             + "\n".join(lines) + f"\n\n{cap_note(b)}\n\n"
             f"Message to send {FRIEND}:\n\n{msg}\n\nEdit: {link(f'/week/{monday}')}\n")
    send_email(
        subject=f"🚗 {FRIEND} owes {fmt(b['fran'])} — w/c {week_label(monday)}",
        text=text,
        html_body=page(f"w/c {week_label(monday)}", summary_body(monday, b, show_edit=True)),
    )


# ── HTML ───────────────────────────────────────────────────────────────────────
CSS = """
body{font-family:-apple-system,system-ui,sans-serif;max-width:560px;margin:24px auto;padding:0 14px;color:#222}
h1{font-size:20px} table{border-collapse:collapse;width:100%} td,th{padding:8px 4px;text-align:center;border-bottom:1px solid #eee}
td:first-child,th:first-child{text-align:left} input[type=checkbox]{width:22px;height:22px}
select{font-size:15px} .btn,button{display:inline-block;background:#1a73e8;color:#fff;border:0;border-radius:8px;
padding:12px 18px;font-size:16px;text-decoration:none;margin-top:16px} .total{font-size:22px;font-weight:600}
.muted{color:#777;font-size:14px} textarea{width:100%;height:130px;font-size:15px}
"""

def page(title: str, body: str) -> str:
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{esc(title)}</title><style>{CSS}</style></head>"
            f"<body><h1>🚗 {esc(title)}</h1>{body}</body></html>")


def form_page(monday: str) -> str:
    rows = ""
    for i, day in enumerate(week_days(monday)):
        e = db.get_day(day)
        if is_weekend(day):
            opts = [("evening", f"£{db.EVENING_RATE:.2f}"), ("none", "None")]
        else:
            opts = [("day", f"Day £{db.WEEKDAY_RATE:.2f}"),
                    ("evening", f"Eve £{db.EVENING_RATE:.2f}"), ("none", "None")]
        sel = "".join(f"<option value='{v}'{' selected' if e['parking'] == v else ''}>{esc(lbl)}</option>"
                      for v, lbl in opts)
        chk = lambda k: " checked" if e[k] else ""
        rows += (f"<tr><td>{esc(day_label(day))}</td>"
                 f"<td><input type='checkbox' name='there_{i}'{chk('there')}></td>"
                 f"<td><input type='checkbox' name='back_{i}'{chk('back')}></td>"
                 f"<td><input type='checkbox' name='alone_{i}'{chk('alone')}></td>"
                 f"<td><select name='park_{i}'>{sel}</select></td></tr>")
    action = esc(link(f"/week/{monday}"))
    return page(
        f"w/c {week_label(monday)}",
        f"<p>{esc(ask_question())}</p>"
        f"<form method='post' action='{action}'><table>"
        f"<tr><th></th><th>{esc(FRIEND)}<br>there</th><th>{esc(FRIEND)}<br>back</th>"
        f"<th>Drove<br>alone</th><th>Parking</th></tr>{rows}</table>"
        f"<button type='submit'>Work it out</button></form>"
        f"<p class='muted'>Warwick staff parking: £{db.WEEKDAY_RATE:.2f} day / £{db.EVENING_RATE:.2f} "
        f"evening &amp; weekend, max {fmt(db.WEEKLY_CAP)}/week. Petrol {fmt(db.PETROL_EACH_WAY)} each way.</p>",
    )


def summary_body(monday: str, b, show_edit: bool) -> str:
    rows = ""
    for r in b["rows"]:
        if not r["drove"]:
            continue
        park = fmt(r["parking"]) if r["parking_raw"] else "—"
        rows += (f"<tr><td>{esc(day_label(r['date']))}</td><td>{esc(trip_label(r))}</td>"
                 f"<td>{fmt(r['petrol'])}</td><td>{park}</td><td>{fmt(r['fran_owes'])}</td></tr>")
    table = (f"<table><tr><th></th><th></th><th>Petrol</th><th>Parking</th><th>{esc(FRIEND)}</th></tr>"
             f"{rows}</table>") if rows else "<p>No driving logged.</p>"
    edit = f"<p><a href='{esc(link(f'/week/{monday}'))}'>✏️ Edit this week</a></p>" if show_edit else ""
    return (f"<p class='total'>{esc(FRIEND)} owes {fmt(b['fran'])}</p>"
            f"<p class='muted'>petrol {fmt(b['fran_pet'])} + parking {fmt(b['fran_park'])} · "
            f"{esc(cap_note(b))}</p>{table}"
            f"<p>Message to send {esc(FRIEND)}:</p><textarea readonly>{esc(fran_message(b))}</textarea>{edit}")


# ── Web server ─────────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    def _authed(self, qs) -> bool:
        return hmac.compare_digest(qs.get("t", [""])[0].encode(), FORM_TOKEN.encode())

    def _send(self, code: int, body: str, ctype="text/html; charset=utf-8"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, url: str):
        self.send_response(303)
        self.send_header("Location", url)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _route(self):
        u     = urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        return parts, parse_qs(u.query)

    def do_GET(self):
        parts, qs = self._route()
        if parts == ["health"]:
            return self._send(200, "ok", "text/plain")
        if not self._authed(qs):
            return self._send(403, "Forbidden", "text/plain")

        if not parts:
            return self._redirect(link(f"/week/{current_monday()}"))
        if parts == ["send"]:
            send_ask_email(current_monday())
            return self._send(200, page("Sent", "<p>Email sent ✅</p>"))
        if len(parts) in (2, 3) and parts[0] == "week" and (monday := valid_monday(parts[1])):
            if len(parts) == 2:
                return self._send(200, form_page(monday))
            if parts[2] == "summary":
                b    = db.week_breakdown(week_days(monday))
                note = "" if qs.get("sent", ["1"])[0] == "1" else \
                       "<p class='muted'>⚠️ Couldn't send the summary email — check SMTP settings.</p>"
                return self._send(200, page(f"w/c {week_label(monday)}",
                                            summary_body(monday, b, show_edit=True) + note))
        self._send(404, "Not found", "text/plain")

    def do_POST(self):
        parts, qs = self._route()
        if not self._authed(qs):
            return self._send(403, "Forbidden", "text/plain")
        if not (len(parts) == 2 and parts[0] == "week" and (monday := valid_monday(parts[1]))):
            return self._send(404, "Not found", "text/plain")

        length = int(self.headers.get("Content-Length", 0))
        form   = parse_qs(self.rfile.read(length).decode())
        entries = {}
        for i, day in enumerate(week_days(monday)):
            park = form.get(f"park_{i}", ["none"])[0]
            if park not in ("day", "evening", "none"):
                park = "none"
            if park == "day" and is_weekend(day):
                park = "evening"
            entries[day] = {
                "there":   f"there_{i}" in form,
                "back":    f"back_{i}" in form,
                "alone":   f"alone_{i}" in form,
                "parking": park,
            }
        db.save_days(entries)

        sent = "1"
        try:
            send_summary_email(monday, db.week_breakdown(week_days(monday)))
        except Exception:
            logger.exception("Summary email failed")
            sent = "0"
        self._redirect(link(f"/week/{monday}/summary") + f"&sent={sent}")

    def log_message(self, format, *args):
        # keep the token out of the logs
        logger.info(f"{self.command} {urlparse(self.path).path}")


# ── Scheduler ──────────────────────────────────────────────────────────────────
def scheduler():
    while True:
        try:
            now    = datetime.now(TZ)
            monday = current_monday()
            if now.weekday() == SEND_WEEKDAY and now.hour >= SEND_HOUR and db.last_sent() != monday:
                send_ask_email(monday)
                db.set_last_sent(monday)
        except Exception:
            logger.exception("Scheduled email failed — will retry")
        _time.sleep(60)


# ── Main ───────────────────────────────────────────────────────────────────────
def main():
    threading.Thread(target=scheduler, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    logger.info(f"Listening on {PORT} — weekly email Sat {SEND_HOUR}:00 to {EMAIL_TO}")
    server.serve_forever()

if __name__ == "__main__":
    main()
