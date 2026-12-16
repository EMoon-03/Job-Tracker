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
