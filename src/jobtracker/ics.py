"""Calendar files (.ics) for the dates the tracker knows: each application's next step and
each wishlist role's apply-by date. Dates have no time of day, so every event is all-day.
"""

from __future__ import annotations

import datetime as dt

STAGE_LABEL = {"wishlist": "Wishlist", "applied": "Applied", "assessment": "Assessment", "interview": "Interviewing",
               "offer": "Offer"}
OPEN = tuple(STAGE_LABEL)


def _text(value: str) -> str:
    """Escape a value the way RFC 5545 asks: backslash, semicolon, comma and line breaks."""
    return (value.replace("\\", "\\\\").replace(";", "\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def _fold(line: str) -> str:
    """Lines longer than 75 bytes continue on the next line after a space, never splitting a character."""
    out, current = [], b""
    for ch in line:
        piece = ch.encode("utf-8")
        if len(current) + len(piece) > (75 if not out else 74):
            out.append(current)
            current = b""
        current += piece
    out.append(current)
    return "\r\n ".join(part.decode("utf-8") for part in out)


def _event(uid: str, day: dt.date, summary: str, description: str, url: str, stamp: dt.datetime) -> list[str]:
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp:%Y%m%dT%H%M%SZ}",
             f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + dt.timedelta(days=1):%Y%m%d}",
             f"SUMMARY:{_text(summary)}", "TRANSP:TRANSPARENT"]
    if description:
        lines.append(f"DESCRIPTION:{_text(description)}")
    if url:
        lines.append(f"URL:{url}")
    return [*lines, "END:VEVENT"]


def events_for(app: dict) -> list[tuple[str, dt.date, str]]:
    """(kind, day, summary) for the dates worth putting on a calendar. Closed applications have none."""
    if app.get("stage") not in OPEN:
        return []
    who = app["company"] + (f" ({app['role']})" if app.get("role") else "")
    out = []
    if app.get("followUp"):
        out.append(("next", dt.date.fromisoformat(app["followUp"]), f"{app.get('nextStep') or 'Follow up'}: {who}"))
    if app.get("stage") == "wishlist" and app.get("deadline"):
        out.append(("deadline", dt.date.fromisoformat(app["deadline"]), f"Last day to apply: {who}"))
    return out


def calendar(apps: list[dict], now: dt.datetime | None = None, since: dt.date | None = None) -> str:
    """One calendar holding every dated next step and deadline in `apps`, on or after `since`."""
    stamp = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//jobtracker//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             "X-WR-CALNAME:Job tracker"]
    for app in apps:
        details = "\n".join(x for x in (
            f"Stage: {STAGE_LABEL.get(app.get('stage', ''), app.get('stage', ''))}",
            f"Contact: {app['contact']}" if app.get("contact") else "",
            f"Location: {app['location']}" if app.get("location") else "") if x)
        for kind, day, summary in events_for(app):
            if since and day < since:
                continue
            # The same id every time, so importing again updates the event instead of duplicating it.
            lines += _event(f"{app['id']}-{kind}@jobtracker", day, summary, details, app.get("url", ""), stamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
