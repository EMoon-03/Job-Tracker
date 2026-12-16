"""Measure how well the Gmail sync sorts real emails into kinds (applied, rejected, interview, ...).

A test set is a folder with one `ID.json` per email and a `labels.csv` that says what each email really is.
`jobtracker eval-email-fetch FOLDER` downloads your own mail into that shape; `jobtracker eval-email FOLDER`
runs every labeled email through `classify.classify`, the same rules the sync uses, and reports precision and
recall per kind. Nothing here touches the database.

    labels.csv:  id,label,note,date,from,subject      (only id and label are read; the rest is for the labeler)
    ID.json:     {"id": "...", "date": "2026-11-23", "from_name": "...", "from_addr": "...", "subject": "...", "body": "..."}
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import json
from pathlib import Path

from . import evals
from .classify import classify

# Every kind `classify` can return. "other" is everything the sync should ignore.
KINDS = ("applied", "assessment", "assessment_done", "interview", "offer", "rejected", "viewed", "other")
LABELS_FILE = "labels.csv"
COLUMNS = ("id", "label", "note", "date", "from", "subject")
# A kind with fewer labeled emails than this is reported, but its numbers mean little.
FEW = 5


@dataclasses.dataclass(frozen=True)
class Email:
    id: str
    label: str
    subject: str
    body: str
    from_name: str = ""
    from_addr: str = ""
    date: str = ""


# ---------------------------------------------------------------- test set

def _read_labels(folder: Path) -> list[dict[str, str]]:
    path = folder / LABELS_FILE
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return [{k: (v or "").strip() for k, v in row.items() if k} for row in csv.DictReader(f)]


def load_emails(folder: Path) -> tuple[list[Email], list[str], list[str]]:
    """Read every labeled email in `folder`.

    Returns the emails, the ids that have no label yet, and the labeled ids whose email file is missing.
    """
    if not folder.is_dir():
        raise evals.EvalError(f"{folder} is not a folder")
    rows = _read_labels(folder)
    if not rows:
        raise evals.EvalError(f"{folder / LABELS_FILE} is missing or empty (see evals/README.md)")
    emails, unlabeled, missing, seen = [], [], [], set()
    for n, row in enumerate(rows, start=2):
        mail_id, label = row.get("id", ""), row.get("label", "").lower()
        if not mail_id:
            raise evals.EvalError(f"{LABELS_FILE} line {n}: no id")
        if mail_id in seen:
            raise evals.EvalError(f"{LABELS_FILE} line {n}: id {mail_id} appears twice")
        seen.add(mail_id)
        if not label:
            unlabeled.append(mail_id)
            continue
        if label not in KINDS:
            raise evals.EvalError(f"{LABELS_FILE} line {n}: label {label!r} is not one of {', '.join(KINDS)}")
        path = folder / f"{mail_id}.json"
        if not path.is_file():
            missing.append(mail_id)
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise evals.EvalError(f"{path.name} isn't valid JSON: {e}") from e
        emails.append(Email(id=mail_id, label=label, subject=str(raw.get("subject", "")), body=str(raw.get("body", "")),
                            from_name=str(raw.get("from_name", "")), from_addr=str(raw.get("from_addr", "")),
                            date=str(raw.get("date", ""))))
    return emails, unlabeled, missing


def save_fetched(folder: Path, mails: list, skip: tuple[str, ...] = ()) -> tuple[int, int]:
    """Write fetched mail into `folder` and add a blank row to labels.csv for each one that has none.

    `mails` are gmail_sync.Mail objects; senders containing any of `skip` are left out. Existing labels are
    never changed. Returns (emails written, rows added).
    """
    folder.mkdir(parents=True, exist_ok=True)
    rows = _read_labels(folder)
    by_id = {r["id"]: r for r in rows}
    written = added = 0
    for m in sorted(mails, key=lambda m: m.received_at, reverse=True):
        if any(s and s in m.sender_addr for s in skip):
            continue
        day = m.received_at.astimezone(dt.UTC).date().isoformat()
        (folder / f"{m.gm_msgid}.json").write_text(json.dumps(
            {"id": m.gm_msgid, "date": day, "from_name": m.sender_name, "from_addr": m.sender_addr,
             "subject": m.subject, "body": m.body}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written += 1
        row = by_id.get(m.gm_msgid)
        if row is None:
            row = by_id[m.gm_msgid] = {"id": m.gm_msgid, "label": "", "note": ""}
            rows.append(row)
            added += 1
        # Fill in the columns a person needs to label the row without opening the email.
        row.update({"date": row.get("date") or day, "from": row.get("from") or m.sender_addr,
                    "subject": row.get("subject") or m.subject})
    with (folder / LABELS_FILE).open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows({c: r.get(c, "") for c in COLUMNS} for r in rows)
    return written, added


# ---------------------------------------------------------------- run

def run(emails: list[Email]) -> dict:
    """Classify every email. The result is plain data, so it can be saved and summarized later."""
    cases = []
    for e in emails:
        got = classify(e.subject, e.body, e.from_name, e.from_addr).kind
        cases.append({"id": e.id, "date": e.date, "subject": e.subject, "expected": e.label, "predicted": got})
    return {"ran_at": dt.datetime.now().isoformat(timespec="seconds"), "emails": len(cases), "cases": cases}


def _ratio(hit: int, total: int) -> float | None:
    return hit / total if total else None


def summarize(result: dict) -> dict:
    cases = result["cases"]
    rows = [(int(c["expected"] == c["predicted"]), 1) for c in cases]
    kinds = {}
    for k in KINDS:
        tp = sum(c["expected"] == k and c["predicted"] == k for c in cases)
        labeled = sum(c["expected"] == k for c in cases)        # how many emails really are this kind
        claimed = sum(c["predicted"] == k for c in cases)       # how many the rules called this kind
        if not labeled and not claimed:
            continue
        p, r = _ratio(tp, claimed), _ratio(tp, labeled)
        f1 = 2 * p * r / (p + r) if p and r else (0.0 if labeled else None)
        kinds[k] = {"emails": labeled, "claimed": claimed, "correct": tp, "precision": p, "recall": r, "f1": f1}
    scored = [v["f1"] for v in kinds.values() if v["emails"] and v["f1"] is not None]
    confusion = {}
    for c in cases:
        if c["expected"] != c["predicted"]:
            pair = (c["expected"], c["predicted"])
            confusion[pair] = confusion.get(pair, 0) + 1
    return {"emails": len(cases), "correct": sum(r[0] for r in rows), "accuracy": evals._share(rows),
            "interval": evals._interval(rows, evals._share),
            # The plain average over kinds, so a rare kind (an offer) counts as much as a common one.
            "macro_f1": sum(scored) / len(scored) if scored else 0.0,
            "kinds": kinds,
            "confusion": sorted(confusion.items(), key=lambda kv: (-kv[1], kv[0]))}


# ---------------------------------------------------------------- report

def _num(x: float | None) -> str:
    return "–" if x is None else evals._pct(x)


def report(result: dict, summary: dict | None = None, misses: bool = True) -> str:
    """Markdown. With misses=False it holds only counts and percentages, nothing from the emails themselves."""
    s = summary or summarize(result)
    lo_hi = f" (95% interval {evals._pct(s['interval'][0])} to {evals._pct(s['interval'][1])})" if s["interval"] else ""
    lines = ["# Email classification", "",
             f"{s['emails']} labeled emails. **{evals._pct(s['accuracy'])} sorted into the right kind**{lo_hi}; "
             f"macro F1 {evals._pct(s['macro_f1'])}.", "",
             "| Kind | Emails | Precision | Recall | F1 |", "| --- | ---: | ---: | ---: | ---: |"]
    for k, v in s["kinds"].items():
        few = " *" if v["emails"] < FEW else ""
        lines.append(f"| {k}{few} | {v['emails']} | {_num(v['precision'])} | {_num(v['recall'])} | {_num(v['f1'])} |")
    if any(v["emails"] < FEW for v in s["kinds"].values()):
        lines += ["", f"\\* Fewer than {FEW} labeled emails of this kind: too few for the numbers to mean much."]
    lines += ["", "Precision: of the emails the rules called this kind, the share that really were. "
              "Recall: of the emails that really were this kind, the share the rules caught."]
    if s["confusion"]:
        lines += ["", "## Mix-ups", "", "| Really | Sorted as | Emails |", "| --- | --- | ---: |"]
        lines += [f"| {a} | {b} | {n} |" for (a, b), n in s["confusion"]]
    if misses:
        wrong = [c for c in result["cases"] if c["expected"] != c["predicted"]]
        if wrong:
            lines += ["", "## Every miss", "", "| Date | Subject | Really | Sorted as |", "| --- | --- | --- | --- |"]
            lines += [f"| {c['date']} | {evals._cell(c['subject'][:90])} | {c['expected']} | {c['predicted']} |"
                      for c in sorted(wrong, key=lambda c: (c["expected"], c["predicted"], c["date"]))]
    return "\n".join(lines) + "\n"
