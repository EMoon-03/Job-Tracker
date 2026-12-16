"""Time in each stage: the SQL view and the numbers the Stats page shows."""

import datetime as dt

import psycopg
from psycopg.rows import dict_row

from conftest import TEST_DB
from test_api import make


def ago(days):
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def stage(day, name):
    return {"date": day, "kind": "stage", "stage": name, "text": ""}


def test_spans_and_stage_times(client):
    # applied 30 days ago -> assessment after 10 days -> interview after 4 more, still there
    a, _ = make(client, company="Harborline", stage="interview", appliedDate=ago(30),
                events=[stage(ago(30), "applied"), {"date": ago(25), "kind": "note", "text": "emailed"},
                        stage(ago(20), "assessment"), stage(ago(16), "interview")])
    # applied 20 days ago -> rejected after 6
    make(client, company="Pinecrest", stage="rejected", appliedDate=ago(20), events=[stage(ago(20), "applied"), stage(ago(14), "rejected")])
    # applied 8 days ago, still waiting
    make(client, company="Quillmark", stage="applied", appliedDate=ago(8), events=[stage(ago(8), "applied")])
    # marked applied with a date but no stage event in its timeline
    make(client, company="Copperline", stage="applied", appliedDate=ago(3), events=[])
    make(client, company="Wish Co", stage="wishlist", appliedDate=None, events=[])

    with psycopg.connect(TEST_DB, row_factory=dict_row) as c:
        spans = c.execute("""SELECT stage, next_stage, days, is_current FROM application_stage_spans
                             WHERE application_id = %s ORDER BY entered_on""", (a,)).fetchall()
    assert [(s["stage"], s["next_stage"], s["days"], s["is_current"]) for s in spans] == [
        ("applied", "assessment", 10, False), ("assessment", "interview", 4, False), ("interview", None, 16, True)]

    by = {s["stage"]: s for s in client.get("/api/stats/stages").json()}
    assert list(by) == ["applied", "assessment", "interview"]
    assert (by["applied"]["finished"], by["applied"]["medianDays"]) == (2, 8.0)          # 10 and 6 days
    assert by["applied"]["next"] == {"assessment": 1, "rejected": 1}
    assert (by["applied"]["waiting"], by["applied"]["waitingMedianDays"]) == (2, 5.5)    # 8 and 3 days so far
    assert (by["assessment"]["finished"], by["assessment"]["medianDays"], by["assessment"]["waiting"]) == (1, 4.0, 0)
    assert (by["interview"]["finished"], by["interview"]["medianDays"]) == (0, None)
    assert (by["interview"]["waiting"], by["interview"]["waitingMedianDays"]) == (1, 16.0)


def test_stage_times_with_no_applications(client):
    assert [(s["finished"], s["waiting"], s["next"]) for s in client.get("/api/stats/stages").json()] == [(0, 0, {})] * 3
