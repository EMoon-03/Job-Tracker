"""Measure how well "Fill from a job posting" reads real postings.

A test set is a folder of pairs: `name.txt` (a posting, pasted as-is) and `name.json` (the right answers,
filled in by hand). `jobtracker eval-extract FOLDER` runs every posting through each AI that has a key,
compares the result field by field, and writes a report. Nothing here touches the database.

A label file looks like this. Leave a field out to skip it; "" means the posting doesn't state it, so the
model should leave it blank; a list means any of those answers is right.

    {"as_of": "2026-12-14",
     "expected": {"company": ["Fennel & Co.", "Fennel"], "role": "Technology Consulting Analyst",
                  "type": "Full-time", "location": "New York, NY", "salary": "$95k", "deadline": ""}}
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import random
import re
import statistics
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from . import extract

if TYPE_CHECKING:
    from .config import Settings

FIELDS = ("company", "role", "type", "sector", "location", "mode", "salary", "deadline", "url")
CHOICES = {"type": extract.TYPES, "sector": extract.SECTORS, "mode": extract.MODES}
RESAMPLES = 10_000


class EvalError(ValueError):
    """A problem with the test set that the person running the eval can fix."""


@dataclasses.dataclass(frozen=True)
class Case:
    name: str
    text: str
    as_of: dt.date                       # "today" in the prompt, so relative deadlines resolve the same every run
    expected: dict[str, list[str]]       # field -> accepted answers; [""] means the posting doesn't state it


# ---------------------------------------------------------------- test set

def load_cases(folder: Path) -> tuple[list[Case], list[str]]:
    """Read every labeled posting in `folder`. Returns the cases and the names of postings with no labels yet."""
    if not folder.is_dir():
        raise EvalError(f"{folder} is not a folder")
    cases, unlabeled = [], []
    for txt in sorted(folder.glob("*.txt")):
        labels = txt.with_suffix(".json")
        if not labels.is_file():
            unlabeled.append(txt.stem)
            continue
        try:
            raw = json.loads(labels.read_text("utf-8"))
        except json.JSONDecodeError as e:
            raise EvalError(f"{labels.name}: not valid JSON ({e})") from e
        cases.append(Case(txt.stem, txt.read_text("utf-8"), _as_of(raw, labels.name), _expected(raw, labels.name)))
    return cases, unlabeled


def _as_of(raw: dict, where: str) -> dt.date:
    try:
        return dt.date.fromisoformat(raw["as_of"]) if raw.get("as_of") else dt.date.today()
    except (TypeError, ValueError):
        raise EvalError(f'{where}: "as_of" must look like 2026-12-14') from None


def _expected(raw: dict, where: str) -> dict[str, list[str]]:
    exp = raw.get("expected") if isinstance(raw, dict) else None
    if not isinstance(exp, dict) or not exp:
        raise EvalError(f'{where}: needs an "expected" object with at least one field')
    out = {}
    for field, value in exp.items():
        if field not in FIELDS:
            raise EvalError(f'{where}: unknown field "{field}" (use {", ".join(FIELDS)})')
        answers = value if isinstance(value, list) else [value]
        if not answers or not all(isinstance(a, str) for a in answers):
            raise EvalError(f'{where}: fill in "{field}" or delete it ("" means the posting doesn\'t say)')
        answers = [a.strip() for a in answers]
        for a in answers:
            if a and field in CHOICES and a not in CHOICES[field]:
                raise EvalError(f'{where}: "{field}" must be one of {", ".join(sorted(CHOICES[field]))} or ""')
            if a and field == "deadline":
                try:
                    dt.date.fromisoformat(a)
                except ValueError:
                    raise EvalError(f'{where}: "deadline" must look like 2026-12-31 or ""') from None
        out[field] = answers
    return out


def write_label_templates(folder: Path) -> list[str]:
    """Create a blank `name.json` beside every `name.txt` that has none. null marks a field not labeled yet."""
    if not folder.is_dir():
        raise EvalError(f"{folder} is not a folder")
    made = []
    for txt in sorted(folder.glob("*.txt")):
        labels = txt.with_suffix(".json")
        if labels.exists():
            continue
        blank = {"as_of": dt.date.today().isoformat(), "expected": dict.fromkeys(FIELDS)}
        labels.write_text(json.dumps(blank, indent=2) + "\n", "utf-8")
        made.append(labels.name)
    return made


# ---------------------------------------------------------------- scoring

_SUFFIXES = {"inc", "incorporated", "llc", "llp", "lp", "ltd", "limited", "corp", "corporation", "co", "company", "plc"}
_STATES = dict(pair.split(":") for pair in (
    "alabama:al,alaska:ak,arizona:az,arkansas:ar,california:ca,colorado:co,connecticut:ct,delaware:de,"
    "district of columbia:dc,florida:fl,georgia:ga,hawaii:hi,idaho:id,illinois:il,indiana:in,iowa:ia,kansas:ks,"
    "kentucky:ky,louisiana:la,maine:me,maryland:md,massachusetts:ma,michigan:mi,minnesota:mn,mississippi:ms,"
    "missouri:mo,montana:mt,nebraska:ne,nevada:nv,new hampshire:nh,new jersey:nj,new mexico:nm,new york:ny,"
    "north carolina:nc,north dakota:nd,ohio:oh,oklahoma:ok,oregon:or,pennsylvania:pa,rhode island:ri,"
    "south carolina:sc,south dakota:sd,tennessee:tn,texas:tx,utah:ut,vermont:vt,virginia:va,washington:wa,"
    "west virginia:wv,wisconsin:wi,wyoming:wy").split(","))
_COUNTRY = re.compile(r",?\s*(united states(\s+of\s+america)?|u\.?s\.?a?\.?)\s*$")
_ZIP = re.compile(r"\s+\d{5}(-\d{4})?\s*$")
_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k(?![a-z]))?")
_PERIODS = (("hour", r"/\s*h|hourly|\bhour\b|\bhr\b"), ("week", r"/\s*w|weekly|\bweek\b|\bwk\b"),
            ("month", r"/\s*mo|monthly|\bmonth\b"), ("year", r"/\s*y|annual|yearly|\byear\b|\byr\b"))


def _squash(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.casefold())


def _company(s: str) -> str:
    words = re.findall(r"[^\W_]+", s.casefold())
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    if len(words) > 1 and words[0] == "the":
        words.pop(0)
    return "".join(words)


def _location(s: str) -> str:
    s = _ZIP.sub("", _COUNTRY.sub("", s.casefold().strip()))
    parts = [p.strip() for p in s.split(",") if p.strip()]
    if len(parts) > 1:
        parts[-1] = _STATES.get(parts[-1], parts[-1])
    return _squash(",".join(parts))


def _pay(s: str) -> tuple[frozenset[float], str | None]:
    """The amounts in a pay string and its period, so "$135,000.00-$155,000.00" equals "$135k-155k"."""
    low = s.casefold()
    found = [(float(n.replace(",", "")), bool(k)) for n, k in _AMOUNT.findall(low)]
    shorthand = any(k for _, k in found)          # "$135-155k": the k covers both numbers
    amounts = frozenset(round(v * 1000 if k or (shorthand and v < 1000) else v, 2) for v, k in found)
    period = next((name for name, pattern in _PERIODS if re.search(pattern, low)), None)
    return amounts, period


def same(field: str, got: str, want: str) -> bool:
    """Whether two answers for a field mean the same thing, ignoring formatting."""
    if field == "company":
        return _company(got) == _company(want)
    if field == "location":
        return _location(got) == _location(want)
    if field == "salary":
        (a, pa), (b, pb) = _pay(got), _pay(want)
        if not a or not b:
            return _squash(got) == _squash(want)
        return a == b and (pa == pb or pa is None or pb is None)
    if field == "url":
        return got.strip().rstrip("/").casefold() == want.strip().rstrip("/").casefold()
    if field == "role":
        return _squash(got) == _squash(want)
    return got == want                            # type, sector, mode, deadline: exact


def judge(field: str, got: str, accepted: list[str]) -> str:
    """correct, wrong (a different value), missed (left blank), or invented (filled a field the posting leaves blank)."""
    if not got:
        return "correct" if "" in accepted else "missed"
    if any(a and same(field, got, a) for a in accepted):
        return "correct"
    return "invented" if not any(accepted) else "wrong"


# ---------------------------------------------------------------- running

def prompt_id() -> str:
    """Short fingerprint of the extraction prompt, so a result can be tied to the prompt that produced it."""
    return hashlib.sha256(extract.PROMPT.encode()).hexdigest()[:8]


def run(cases: list[Case], settings: Settings, providers: list[str],
        progress: Callable[[str], None] | None = None) -> dict:
    """Run every case through each provider. A failed call marks all of its fields "failed": none count as correct,
    not even the ones the posting leaves blank."""
    result = {"ran_at": dt.datetime.now().isoformat(timespec="seconds"), "prompt": prompt_id(),
              "postings": len(cases), "providers": {}}
    for name in providers:
        s = dataclasses.replace(settings, ai_provider=name)
        model = s.claude_model if name == "claude" else s.openai_model
        rows = []
        for i, case in enumerate(cases, 1):
            if progress:
                progress(f"{extract.PROVIDERS[name][1]} {i}/{len(cases)}: {case.name}")
            started, error = time.perf_counter(), None
            try:
                got = extract.extract_posting(case.text, s, today=case.as_of)
            except Exception as e:  # noqa: BLE001 - any SDK or parsing error is a failed call, not a crash
                got, error = {}, f"{type(e).__name__}: {e}"[:300]
            rows.append({"name": case.name, "seconds": round(time.perf_counter() - started, 3), "error": error,
                         "predicted": {f: got.get(f, "") for f in case.expected},
                         "expected": case.expected,
                         "outcomes": {f: "failed" if error else judge(f, got.get(f, ""), ok)
                                      for f, ok in case.expected.items()}})
        result["providers"][name] = {"label": extract.PROVIDERS[name][1], "model": model, "cases": rows}
    return result


# ---------------------------------------------------------------- statistics

def _interval(rows: list[tuple], stat: Callable[[list[tuple]], float], seed: int = 0) -> tuple[float, float] | None:
    """95% bootstrap interval, resampling whole postings: fields in one posting succeed or fail together."""
    if len(rows) < 2:
        return None
    rng, n = random.Random(seed), len(rows)
    draws = sorted(stat(rng.choices(rows, k=n)) for _ in range(RESAMPLES))
    return draws[int(0.025 * RESAMPLES)], draws[int(0.975 * RESAMPLES) - 1]


def _share(rows: list[tuple]) -> float:
    total = sum(r[-1] for r in rows)
    return sum(r[0] for r in rows) / total if total else 0.0


def _gap(rows: list[tuple]) -> float:
    total = sum(r[-1] for r in rows)
    return (sum(r[0] for r in rows) - sum(r[1] for r in rows)) / total if total else 0.0


def summarize(result: dict) -> dict:
    """Turn raw outcomes into the numbers the report shows."""
    out = {"providers": {}, "pairs": []}
    for name, p in result["providers"].items():
        cases = p["cases"]
        per_posting = [(sum(o == "correct" for o in c["outcomes"].values()), len(c["outcomes"])) for c in cases]
        by_field = {}
        for f in FIELDS:
            marks = [c["outcomes"][f] for c in cases if f in c["outcomes"]]
            if marks:
                by_field[f] = (marks.count("correct"), len(marks))
        blanks = [o for c in cases for f, o in c["outcomes"].items() if not any(c["expected"][f])]
        out["providers"][name] = {
            "label": p["label"], "model": p["model"],
            "correct": sum(c for c, _ in per_posting), "fields": sum(n for _, n in per_posting),
            "accuracy": _share(per_posting), "interval": _interval(per_posting, _share),
            "clean_postings": sum(c == n for c, n in per_posting),
            "invented": blanks.count("invented"), "blank_fields": len(blanks),
            "failed": sum(1 for c in cases if c["error"]),
            "median_seconds": statistics.median(c["seconds"] for c in cases) if cases else 0.0,
            "by_field": by_field,
        }
    names = list(result["providers"])
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            rows, a_only, b_only = [], 0, 0
            for ca, cb in zip(result["providers"][a]["cases"], result["providers"][b]["cases"], strict=True):
                right_a = [ca["outcomes"][f] == "correct" for f in ca["outcomes"]]
                right_b = [cb["outcomes"][f] == "correct" for f in ca["outcomes"]]
                rows.append((sum(right_a), sum(right_b), len(right_a)))
                a_only += sum(x and not y for x, y in zip(right_a, right_b, strict=True))
                b_only += sum(y and not x for x, y in zip(right_a, right_b, strict=True))
            out["pairs"].append({"a": a, "b": b, "gap": _gap(rows), "interval": _interval(rows, _gap),
                                 "a_only": a_only, "b_only": b_only})
    return out


# ---------------------------------------------------------------- report

def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _cell(value: object) -> str:
    text = " / ".join(value) if isinstance(value, list) else str(value)
    return (text or "(blank)").replace("|", "\\|").replace("\n", " ")


def report(result: dict, summary: dict | None = None, misses: bool = True) -> str:
    """The results as Markdown: headline numbers, accuracy by field, the head-to-head, then every miss."""
    summary = summary or summarize(result)
    stats = list(summary["providers"].values())
    fields = stats[0]["fields"] if stats else 0
    lines = ["# Posting extraction eval", "",
             f"{result['postings']} postings, {fields} labeled fields. Prompt `{result['prompt']}`, "
             f"run {result['ran_at'].replace('T', ' ')}.", ""]

    def row(label: str, cells: list[str]) -> str:
        return f"| {label} | " + " | ".join(cells) + " |"

    def accuracy(s: dict) -> str:
        text = f"{_pct(s['accuracy'])} ({s['correct']} of {s['fields']})"
        return text + (f", 95% CI {_pct(s['interval'][0])} to {_pct(s['interval'][1])}" if s["interval"] else "")

    lines += [row("", [f"{s['label']} (`{s['model']}`)" for s in stats]), row("---", ["---"] * len(stats)),
              row("Fields correct", [accuracy(s) for s in stats]),
              row("Postings with every field correct", [f"{s['clean_postings']} of {result['postings']}" for s in stats]),
              row("Invented values", [f"{s['invented']} of {s['blank_fields']} blank fields" for s in stats]),
              row("Failed calls", [str(s["failed"]) for s in stats]),
              row("Median time per posting", [f"{s['median_seconds']:.1f} s" for s in stats]), "",
              "An invented value is a field the model filled in although the posting doesn't state it. "
              f"Intervals are bootstrap intervals over postings ({RESAMPLES:,} resamples).", "",
              "## By field", "", row("Field", ["Labeled"] + [s["label"] for s in stats]),
              row("---", ["---"] * (len(stats) + 1))]
    for f in FIELDS:
        if any(f in s["by_field"] for s in stats):
            n = next(s["by_field"][f][1] for s in stats if f in s["by_field"])
            lines.append(row(f, [str(n)] + [_pct(s["by_field"][f][0] / s["by_field"][f][1]) for s in stats]))

    for pair in summary["pairs"]:
        a, b = summary["providers"][pair["a"]]["label"], summary["providers"][pair["b"]]["label"]
        lines += ["", f"## {a} vs {b}", ""]
        text = f"{a} minus {b}: {100 * pair['gap']:+.1f} points"
        if pair["interval"]:
            lo, hi = (100 * v for v in pair["interval"])
            apart = "doesn't include" if lo > 0 or hi < 0 else "includes"
            verdict = "the two differ on this set" if apart == "doesn't include" else "this set doesn't separate the two"
            text += f" (95% CI {lo:+.1f} to {hi:+.1f}). The interval {apart} 0, so {verdict}"
        lines += [text + ".", "",
                  f"{a} right where {b} was not: {pair['a_only']} fields. The reverse: {pair['b_only']} fields."]

    if misses:
        lines += ["", "## Misses", ""]
        rows = [(p["label"], c["name"], f, o, c["expected"][f], c["predicted"][f])
                for p in result["providers"].values() for c in p["cases"]
                for f, o in c["outcomes"].items() if o not in ("correct", "failed")]
        if rows:
            lines += [row("AI", ["Posting", "Field", "Result", "Expected", "Got"]), row("---", ["---"] * 5)]
            lines += [row(r[0], [_cell(v) for v in r[1:]]) for r in rows]
        else:
            lines.append("None.")
        failed = [(p["label"], c["name"], c["error"]) for p in result["providers"].values()
                  for c in p["cases"] if c["error"]]
        if failed:
            lines += ["", "## Failed calls", ""] + [f"- {who}, {name}: {_cell(err)}" for who, name, err in failed]
    return "\n".join(lines) + "\n"


def save(result: dict, out_dir: Path) -> tuple[Path, Path]:
    """Write the raw outcomes (JSON) and the report (Markdown) side by side; returns both paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = "extract-" + result["ran_at"].replace(":", "").replace("-", "").replace("T", "-")
    raw, md = out_dir / f"{stem}.json", out_dir / f"{stem}.md"
    raw.write_text(json.dumps(result, indent=2) + "\n", "utf-8")
    md.write_text(report(result), "utf-8")
    return raw, md
