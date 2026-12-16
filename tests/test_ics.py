"""Calendar files: which dates become events, and that the text follows the iCalendar rules."""

import datetime as dt

from jobtracker import ics
from test_api import make

NOW = dt.datetime(2026, 12, 16, 15, 30, tzinfo=dt.UTC)


def test_calendar_text_follows_the_format():
    app = {"id": "abc", "company": "Tallow, Finch & Co; Ltd", "role": "ML Intern", "stage": "interview",
           "nextStep": "Technical interview with the data platform team, round two of three, on video",
           "followUp": "2026-12-18", "contact": "Dana Whitlock", "location": "", "url": "https://example.com/job/1"}
    text = ics.calendar([app], now=NOW)
    assert text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and text.endswith("END:VEVENT\r\nEND:VCALENDAR\r\n")
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))            # long lines are folded
    unfolded = text.replace("\r\n ", "")
    assert "UID:abc-next@jobtracker\r\n" in unfolded and "DTSTAMP:20261216T153000Z\r\n" in unfolded
    assert "DTSTART;VALUE=DATE:20261218\r\nDTEND;VALUE=DATE:20261219\r\n" in unfolded     # all day
    assert ("SUMMARY:Technical interview with the data platform team\\, round two of three\\, on video: "
            "Tallow\\, Finch & Co\\; Ltd (ML Intern)\r\n") in unfolded
    assert "DESCRIPTION:Stage: Interviewing\\nContact: Dana Whitlock\r\n" in unfolded
    assert "URL:https://example.com/job/1\r\n" in unfolded


def test_which_dates_become_events():
    base = {"id": "1", "company": "Acme", "role": "", "nextStep": "", "followUp": "", "deadline": ""}
    assert ics.events_for({**base, "stage": "applied"}) == []
    assert ics.events_for({**base, "stage": "applied", "followUp": "2026-12-20"}) == [("next", dt.date(2026, 12, 20), "Follow up: Acme")]
    wish = ics.events_for({**base, "stage": "wishlist", "deadline": "2026-12-22", "followUp": "2026-12-19", "nextStep": "Tailor resume"})
    assert [(k, s) for k, _, s in wish] == [("next", "Tailor resume: Acme"), ("deadline", "Last day to apply: Acme")]
    assert ics.events_for({**base, "stage": "applied", "deadline": "2026-12-22"}) == []      # a deadline only matters before you apply
    assert ics.events_for({**base, "stage": "rejected", "followUp": "2026-12-20"}) == []     # closed: nothing to do
    old = ics.calendar([{**base, "stage": "applied", "followUp": "2026-10-01"}], now=NOW, since=dt.date(2026, 11, 16))
    assert "BEGIN:VEVENT" not in old


def test_calendar_endpoints(client):
    soon = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    interview, _ = make(client, company="Harborline", stage="interview", nextStep="Final round", followUp=soon)
    plain, _ = make(client, company="Pinecrest")
    r = client.get(f"/api/applications/{interview}/calendar.ics")
    assert r.status_code == 200 and r.headers["content-type"] == "text/calendar; charset=utf-8"
    assert 'filename="job-tracker-event.ics"' in r.headers["content-disposition"]
    assert "SUMMARY:Final round: Harborline (AI & Data Analytics Intern)" in r.text.replace("\r\n ", "")
    assert client.get(f"/api/applications/{plain}/calendar.ics").status_code == 404
    feed = client.get("/api/calendar.ics")
    assert feed.status_code == 200 and feed.text.count("BEGIN:VEVENT") == 1
