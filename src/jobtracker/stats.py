"""Numbers for the Stats page that are easier to get right in SQL than in the browser."""

from __future__ import annotations

import psycopg

# The stages you wait in. Wishlist isn't waiting on anyone, and the closed stages are the end.
WAITING = ("applied", "assessment", "interview")


def stage_times(conn: psycopg.Connection) -> list[dict]:
    """For each waiting stage: how long finished visits took, what came next, and who is waiting now."""
    done = {r["stage"]: r for r in conn.execute(
        """SELECT stage, count(*) AS n,
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY days) AS median,
                  percentile_cont(0.9) WITHIN GROUP (ORDER BY days) AS p90
           FROM application_stage_spans
           WHERE NOT is_current AND days >= 0 AND stage = ANY(%s)
           GROUP BY stage""", (list(WAITING),))}
    nxt: dict[str, dict[str, int]] = {}
    for r in conn.execute(
            """SELECT stage, next_stage, count(*) AS n FROM application_stage_spans
               WHERE NOT is_current AND stage = ANY(%s) GROUP BY stage, next_stage""", (list(WAITING),)):
        nxt.setdefault(r["stage"], {})[r["next_stage"]] = r["n"]
    # "Now" comes from where each application actually is, so an application whose timeline
    # is missing a stage event still counts.
    now = {r["stage"]: r for r in conn.execute(
        """SELECT a.stage, count(*) AS n,
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY CURRENT_DATE - COALESCE(s.entered_on, a.applied_on, a.created_at::date)) AS median
           FROM applications a
           LEFT JOIN application_stage_spans s ON s.application_id = a.id AND s.is_current AND s.stage = a.stage
           WHERE a.stage = ANY(%s)
           GROUP BY a.stage""", (list(WAITING),))}
    out = []
    for stage in WAITING:
        d, w = done.get(stage), now.get(stage)
        out.append({
            "stage": stage,
            "finished": d["n"] if d else 0,
            "medianDays": round(float(d["median"]), 1) if d else None,
            "p90Days": round(float(d["p90"]), 1) if d else None,
            "next": dict(sorted((nxt.get(stage) or {}).items(), key=lambda kv: -kv[1])),
            "waiting": w["n"] if w else 0,
            "waitingMedianDays": round(float(w["median"]), 1) if w else None,
        })
    return out


# ---------------------------------------------------------------- flow (the Sankey diagram)

PIPELINE = ("applied", "assessment", "interview", "offer")
ENDS = ("rejected", "ghosted", "withdrawn")
SENT = {"applied", "assessment", "interview", "offer", "rejected", "ghosted"}
# Where each node sits, left to right. Everything an application can end on shares the last column.
COLUMN = {"applied": 0, "assessment": 1, "interview": 2,
          "offer": 3, "in_progress": 3, "no_reply": 3, "ghosted": 3, "rejected": 3, "withdrawn": 3}
LABEL = {"applied": "Applied", "assessment": "Assessment", "interview": "Interviewing", "offer": "Offer",
         "in_progress": "In progress", "no_reply": "No reply yet", "ghosted": "Ghosted",
         "rejected": "Rejected", "withdrawn": "Withdrawn"}


def path(app: dict) -> list[str]:
    """The nodes one application passed through, in order, or [] if it was never sent.

    It always starts at "applied" and ends on an outcome: an offer, a closed stage, or a
    waiting node ("no_reply" while nothing has come back, "in_progress" once something has).
    Stages are ordered by how far along they are, not by date, so a timeline entered out of
    order still reads left to right.
    """
    reached = {e["stage"] for e in app.get("events", []) if e.get("kind") == "stage" and e.get("stage")}
    reached.add(app["stage"])
    if not (app.get("appliedDate") or reached & SENT):
        return []
    steps = ["applied"] + [s for s in PIPELINE[1:] if s in reached]
    if app["stage"] in ENDS:
        return [*steps, app["stage"]]
    if steps[-1] == "offer":
        return steps
    return [*steps, "no_reply" if steps == ["applied"] else "in_progress"]


def flow(apps: list[dict]) -> dict:
    """Nodes and links for a Sankey diagram of every sent application."""
    links: dict[tuple[str, str], int] = {}
    through: dict[str, int] = {}
    sent = 0
    for app in apps:
        steps = path(app)
        if not steps:
            continue
        sent += 1
        for node in steps:
            through[node] = through.get(node, 0) + 1
        for a, b in zip(steps, steps[1:], strict=False):
            links[(a, b)] = links.get((a, b), 0) + 1
    order = list(COLUMN)
    return {
        "sent": sent,
        "nodes": [{"id": n, "label": LABEL[n], "column": COLUMN[n], "value": through[n]} for n in order if n in through],
        "links": [{"source": a, "target": b, "value": v}
                  for (a, b), v in sorted(links.items(), key=lambda kv: (order.index(kv[0][0]), order.index(kv[0][1])))],
    }
