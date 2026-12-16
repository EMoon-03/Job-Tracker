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


def app(stage_now, *stages, applied=None):
    return {"stage": stage_now, "appliedDate": applied, "events": [stage(f"2026-11-{i + 1:02d}", s) for i, s in enumerate(stages)]}


def test_each_application_gets_one_path_through_the_stages():
    from jobtracker import stats
    assert stats.path(app("wishlist", "wishlist")) == []                                   # never sent
    assert stats.path(app("withdrawn", "wishlist", "withdrawn")) == []                     # dropped before applying
    assert stats.path(app("applied", "applied")) == ["applied", "no_reply"]
    assert stats.path(app("applied", applied="2026-11-01")) == ["applied", "no_reply"]     # a date but no timeline
    assert stats.path(app("assessment", "applied", "assessment")) == ["applied", "assessment", "in_progress"]
    assert stats.path(app("interview", "applied", "interview")) == ["applied", "interview", "in_progress"]   # skipped a stage
    assert stats.path(app("rejected", "applied", "rejected")) == ["applied", "rejected"]
    assert stats.path(app("rejected", "applied", "assessment", "interview", "rejected")) == ["applied", "assessment", "interview", "rejected"]
    assert stats.path(app("ghosted", "applied", "ghosted")) == ["applied", "ghosted"]
    assert stats.path(app("withdrawn", "applied", "interview", "withdrawn")) == ["applied", "interview", "withdrawn"]
    assert stats.path(app("offer", "applied", "assessment", "interview", "offer")) == ["applied", "assessment", "interview", "offer"]
    assert stats.path(app("rejected", "rejected")) == ["applied", "rejected"]              # rejected with no "applied" entry
    assert stats.path(app("interview", "interview", "applied", "assessment")) == ["applied", "assessment", "interview", "in_progress"]  # out of order


def test_flow_counts_add_up(client):
    make(client, company="A", stage="applied", events=[stage(ago(9), "applied")])
    make(client, company="B", stage="rejected", events=[stage(ago(9), "applied"), stage(ago(5), "rejected")])
    make(client, company="C", stage="rejected", events=[stage(ago(9), "applied"), stage(ago(7), "assessment"), stage(ago(2), "rejected")])
    make(client, company="D", stage="interview", events=[stage(ago(9), "applied"), stage(ago(7), "assessment"), stage(ago(2), "interview")])
    make(client, company="E", stage="offer", events=[stage(ago(9), "applied"), stage(ago(5), "interview"), stage(ago(1), "offer")])
    make(client, company="F", stage="wishlist", appliedDate=None, events=[])
    flow = client.get("/api/stats/flow").json()
    assert flow["sent"] == 5
    assert {n["id"]: (n["column"], n["value"]) for n in flow["nodes"]} == {
        "applied": (0, 5), "assessment": (1, 2), "interview": (2, 2), "offer": (3, 1),
        "in_progress": (3, 1), "no_reply": (3, 1), "rejected": (3, 2)}
    links = {(link["source"], link["target"]): link["value"] for link in flow["links"]}
    assert links == {("applied", "assessment"): 2, ("applied", "interview"): 1, ("applied", "no_reply"): 1, ("applied", "rejected"): 1,
                     ("assessment", "interview"): 1, ("assessment", "rejected"): 1, ("interview", "offer"): 1, ("interview", "in_progress"): 1}
    # Everything that leaves "applied" equals what was sent, and every application ends on exactly one outcome.
    assert sum(v for (a, _), v in links.items() if a == "applied") == flow["sent"]
    assert sum(n["value"] for n in flow["nodes"] if n["column"] == 3) == flow["sent"]
    assert client.get("/api/stats/flow").json()["links"][0] == {"source": "applied", "target": "assessment", "value": 2}


def test_flow_is_only_sent_again_when_it_changed(client):
    for company in ("A", "B", "C"):  # three applications with the same history are one row to the database
        make(client, company=company, stage="applied", events=[stage(ago(4), "applied")])
    first = client.get("/api/stats/flow")
    tag = first.headers["etag"]
    assert first.json()["links"] == [{"source": "applied", "target": "no_reply", "value": 3}]

    same = client.get("/api/stats/flow", headers={"If-None-Match": tag})
    assert (same.status_code, same.content, same.headers["etag"]) == (304, b"", tag)

    make(client, company="D", stage="rejected", events=[stage(ago(4), "applied"), stage(ago(1), "rejected")])
    changed = client.get("/api/stats/flow", headers={"If-None-Match": tag})
    assert changed.status_code == 200 and changed.headers["etag"] != tag
    assert changed.json()["sent"] == 4
