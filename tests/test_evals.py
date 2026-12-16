"""The extraction eval: loading a test set, field scoring, the summary statistics and the CLI (no network)."""

import dataclasses
import datetime as dt
import json
import sys
import types
from pathlib import Path

import pytest

from jobtracker import cli, evals, extract
from jobtracker.config import get_settings

SAMPLE = Path(__file__).resolve().parents[1] / "evals" / "sample"


def _write(folder, name, expected, text="A posting.", as_of="2026-12-14"):
    (folder / f"{name}.txt").write_text(text, "utf-8")
    (folder / f"{name}.json").write_text(json.dumps({"as_of": as_of, "expected": expected}), "utf-8")


# ---------------------------------------------------------------- scoring

@pytest.mark.parametrize("field, got, want", [
    ("company", "JPMorgan Chase & Co.", "JPMorganChase"),
    ("company", "Lockheed Martin Corporation", "lockheed martin"),
    ("company", "The Agency, Inc.", "Agency"),
    ("role", "Software Engineer – Flight Software", "Software Engineer, Flight Software"),
    ("location", "New York, New York, United States", "New York, NY"),
    ("location", "Huntsville, Alabama", "Huntsville, AL"),
    ("location", "New York, NY 10017", "new york, ny"),
    ("location", "Washington, D.C.", "Washington, DC"),
    ("salary", "$135,000.00-$155,000.00", "$135k–$155k"),
    ("salary", "$135-155k", "$135,000 - $155,000 per year"),
    ("salary", "$48 to $55 an hour", "$48-55/hr"),
    ("salary", "$38.50 per hour", "$38.50/hr"),
    ("salary", "$95k", "$95,000"),
    ("salary", "Competitive", "competitive"),
    ("url", "https://Example.com/apply/", "https://example.com/apply"),
    ("deadline", "2027-01-31", "2027-01-31"),
])
def test_formatting_differences_are_not_errors(field, got, want):
    assert evals.same(field, got, want)


@pytest.mark.parametrize("field, got, want", [
    ("company", "Harborline Ledger", "Harborline Bank"),
    ("company", "Co", "Inc"),                               # a suffix alone is still a name
    ("role", "Data Engineer I", "Data Engineer II"),
    ("location", "Newark, NJ", "Newark, DE"),
    ("location", "New York", "New York, NY"),
    ("salary", "$48-55/hr", "$48-55/yr"),                   # same numbers, different period
    ("salary", "$135,000", "$155,000"),
    ("salary", "$7,500 a month", "$7,500,000"),             # the m in "month" is not "million"
    ("type", "internship", "Internship"),                   # dropdown values are exact
    ("deadline", "2027-01-31", "2027-01-30"),
])
def test_real_differences_are_errors(field, got, want):
    assert not evals.same(field, got, want)


def test_judge_names_the_kind_of_miss():
    assert evals.judge("company", "Fennel", ["Fennel & Co.", "Fennel"]) == "correct"
    assert evals.judge("company", "Fenwick", ["Fennel"]) == "wrong"
    assert evals.judge("company", "", ["Fennel"]) == "missed"
    assert evals.judge("deadline", "", [""]) == "correct"            # blank where the posting says nothing
    assert evals.judge("deadline", "2027-01-01", [""]) == "invented"
    assert evals.judge("mode", "", ["", "Hybrid"]) == "correct"      # either answer accepted
    assert evals.judge("mode", "Remote", ["", "Hybrid"]) == "wrong"


# ---------------------------------------------------------------- test set

def test_sample_set_loads():
    cases, unlabeled = evals.load_cases(SAMPLE)
    assert len(cases) == 4 and unlabeled == []
    ridgeback = next(c for c in cases if c.name.startswith("ridgeback"))
    assert ridgeback.as_of == dt.date(2026, 12, 14) and ridgeback.expected["salary"] == [""]
    assert "this Friday" in ridgeback.text


def test_label_templates_then_load(tmp_path):
    (tmp_path / "a.txt").write_text("Posting A", "utf-8")
    _write(tmp_path, "b", {"company": "Basalt Data"})
    assert evals.write_label_templates(tmp_path) == ["a.json"]
    assert evals.write_label_templates(tmp_path) == []                # never overwrites labels
    blank = json.loads((tmp_path / "a.json").read_text("utf-8"))
    assert set(blank["expected"]) == set(evals.FIELDS) and blank["expected"]["company"] is None
    with pytest.raises(evals.EvalError, match='a.json: fill in "company"'):   # an unfilled template can't be scored
        evals.load_cases(tmp_path)


def test_unlabeled_postings_are_reported_not_scored(tmp_path):
    (tmp_path / "new.txt").write_text("Posting", "utf-8")
    _write(tmp_path, "done", {"company": "Basalt Data", "deadline": ""})
    cases, unlabeled = evals.load_cases(tmp_path)
    assert [c.name for c in cases] == ["done"] and unlabeled == ["new"]
    assert cases[0].expected == {"company": ["Basalt Data"], "deadline": [""]}


@pytest.mark.parametrize("expected, message", [
    ({"employer": "X"}, 'unknown field "employer"'),
    ({"type": "Intern"}, '"type" must be one of'),
    ({"deadline": "Jan 31"}, '"deadline" must look like'),
    ({"salary": 95000}, 'fill in "salary"'),
    ({}, 'needs an "expected" object'),
])
def test_bad_labels_name_the_file_and_the_fix(tmp_path, expected, message):
    _write(tmp_path, "case", expected)
    with pytest.raises(evals.EvalError, match="case.json: .*" + message):
        evals.load_cases(tmp_path)


# ---------------------------------------------------------------- running and statistics

def _settings(**kw):
    return dataclasses.replace(get_settings(), anthropic_api_key="a", openai_api_key="o", **kw)


def _case(name, **expected):
    return evals.Case(name, f"posting {name}", dt.date(2026, 12, 14),
                      {k: v if isinstance(v, list) else [v] for k, v in expected.items()})


def test_run_scores_each_ai_and_survives_a_failed_call(monkeypatch):
    seen = []

    def fake(text, settings, today=None):
        seen.append((settings.ai_provider, text, today))
        if settings.ai_provider == "openai" and text == "posting two":
            raise ValueError("ChatGPT didn't return JSON")
        return {"company": "Basalt Data Inc.", "deadline": "2027-01-01", "notes": "ignored"}

    monkeypatch.setattr(extract, "extract_posting", fake)
    cases = [_case("one", company="Basalt Data", deadline="2027-01-01"), _case("two", company="Basalt Data", deadline="")]
    result = evals.run(cases, _settings(), ["claude", "openai"])

    assert seen[0] == ("claude", "posting one", dt.date(2026, 12, 14))           # the case's date, not today's
    claude, chatgpt = result["providers"]["claude"], result["providers"]["openai"]
    assert claude["model"] == get_settings().claude_model and chatgpt["label"] == "ChatGPT"
    assert [c["outcomes"] for c in claude["cases"]] == [
        {"company": "correct", "deadline": "correct"}, {"company": "correct", "deadline": "invented"}]
    failed = chatgpt["cases"][1]
    assert failed["error"].startswith("ValueError") and failed["outcomes"] == {"company": "failed", "deadline": "failed"}

    summary = evals.summarize(result)
    c, g = summary["providers"]["claude"], summary["providers"]["openai"]
    assert (c["correct"], c["fields"], c["clean_postings"], c["invented"], c["blank_fields"], c["failed"]) == (3, 4, 1, 1, 1, 0)
    assert (g["correct"], g["fields"], g["invented"], g["failed"]) == (2, 4, 0, 1)   # a failed call earns nothing
    assert c["by_field"] == {"company": (2, 2), "deadline": (1, 2)}
    pair = summary["pairs"][0]
    assert (pair["a"], pair["b"], pair["gap"], pair["a_only"], pair["b_only"]) == ("claude", "openai", 0.25, 1, 0)
    text = evals.report(result)
    assert "- ChatGPT, two: ValueError: ChatGPT didn't return JSON" in text and "| ChatGPT | two |" not in text


def _result(marks_by_ai):
    """A result where each AI's cases are given as lists of per-field booleans (True = correct)."""
    providers = {}
    for name, postings in marks_by_ai.items():
        providers[name] = {"label": extract.PROVIDERS[name][1], "model": "m", "cases": [
            {"name": f"p{i}", "seconds": 1.0 + i, "error": None,
             "expected": {f: ["x"] for f in evals.FIELDS[:len(marks)]},
             "predicted": {f: "x" if ok else "y" for f, ok in zip(evals.FIELDS, marks, strict=False)},
             "outcomes": {f: "correct" if ok else "wrong" for f, ok in zip(evals.FIELDS, marks, strict=False)}}
            for i, marks in enumerate(postings)]}
    return {"ran_at": "2026-12-14T10:00:00", "prompt": evals.prompt_id(), "postings": len(postings), "providers": providers}


def test_intervals_resample_postings_and_repeat_exactly():
    # 20 postings of 5 fields: 10 perfect, 10 with 3 of 5 right -> 80% overall.
    postings = [[True] * 5] * 10 + [[True, True, True, False, False]] * 10
    summary = evals.summarize(_result({"claude": postings}))
    s = summary["providers"]["claude"]
    assert s["accuracy"] == pytest.approx(0.8) and s["median_seconds"] == pytest.approx(10.5)
    lo, hi = s["interval"]
    assert 0.6 <= lo < 0.8 < hi <= 1.0
    assert 0.70 < lo < 0.76 and 0.84 < hi < 0.90                      # ~±9 points for this spread of postings
    assert evals.summarize(_result({"claude": postings}))["providers"]["claude"]["interval"] == (lo, hi)
    assert evals.summarize(_result({"claude": postings[:1]}))["providers"]["claude"]["interval"] is None
    assert summary["pairs"] == []


def test_head_to_head_interval_shows_whether_the_gap_is_real():
    strong, weak = [[True] * 4] * 30, [[True, True, False, False]] * 30
    clear = evals.summarize(_result({"claude": strong, "openai": weak}))["pairs"][0]
    assert clear["gap"] == pytest.approx(0.5) and clear["interval"][0] > 0 and (clear["a_only"], clear["b_only"]) == (60, 0)
    assert "doesn't include 0, so the two differ" in evals.report(_result({"claude": strong, "openai": weak}))

    mixed_a = [[True, True, True, False]] * 3 + [[True] * 4] * 3
    mixed_b = [[True] * 4] * 3 + [[True, True, False, True]] * 3
    tie = evals.summarize(_result({"claude": mixed_a, "openai": mixed_b}))["pairs"][0]
    assert tie["gap"] == pytest.approx(0.0) and tie["interval"][0] < 0 < tie["interval"][1]
    assert "includes 0, so this set doesn't separate the two" in evals.report(_result({"claude": mixed_a, "openai": mixed_b}))


def test_report_lists_every_miss():
    text = evals.report(_result({"claude": [[True, False], [True, True]]}))
    assert "2 postings, 4 labeled fields" in text and f"Prompt `{evals.prompt_id()}`" in text
    assert "| Fields correct | 75.0% (3 of 4), 95% CI" in text
    assert "| Claude | p0 | role | wrong | x | y |" in text
    assert "## Claude vs" not in text                                  # one AI: nothing to compare
    assert "## Misses" not in evals.report(_result({"claude": [[True]]}), misses=False)
    assert evals.report(_result({"claude": [[True]]})).rstrip().endswith("None.")


def test_prompt_id_follows_the_prompt(monkeypatch):
    before = evals.prompt_id()
    monkeypatch.setattr(extract, "PROMPT", extract.PROMPT + " ")
    assert len(before) == 8 and evals.prompt_id() != before


# ---------------------------------------------------------------- command line

@pytest.fixture
def one_ai(monkeypatch):
    """Claude has a key and an SDK; ChatGPT has neither. No database is needed for either command."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("JOBTRACKER_AI", raising=False)
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "openai", None)
    monkeypatch.setattr("jobtracker.install.ensure_database", lambda url: pytest.fail("eval must not touch the database"))


def test_cli_runs_the_sample_set_and_writes_a_report(one_ai, monkeypatch, tmp_path, capsys):
    answers = {c.name: {f: ok[0] for f, ok in c.expected.items() if ok[0]} for c in evals.load_cases(SAMPLE)[0]}
    by_text = {c.text: c.name for c in evals.load_cases(SAMPLE)[0]}

    def fake(text, settings, today=None):
        got = dict(answers[by_text[text]])
        if by_text[text].startswith("ridgeback"):
            got["deadline"] = (today + dt.timedelta(days=5)).isoformat()   # one day late
        return got

    monkeypatch.setattr(extract, "extract_posting", fake)
    cli.main(["eval-extract", str(SAMPLE), "--out", str(tmp_path / "results")])
    out = capsys.readouterr().out
    assert "4 postings, 36 labeled fields" in out and "97.2% (35 of 36)" in out and "ChatGPT" not in out
    assert "| Postings with every field correct | 3 of 4 |" in out and "| Invented values | 0 of 6 blank fields |" in out
    md, raw = sorted((tmp_path / "results").iterdir(), key=lambda p: p.suffix, reverse=True)
    assert "| Claude | ridgeback-flight-software | deadline | wrong | 2026-12-18 | 2026-12-19 |" in md.read_text("utf-8")
    saved = json.loads(raw.read_text("utf-8"))
    assert saved["prompt"] == evals.prompt_id() and len(saved["providers"]["claude"]["cases"]) == 4


def test_cli_explains_what_is_missing(one_ai, tmp_path, capsys):
    with pytest.raises(SystemExit, match="ChatGPT isn't set up"):
        cli.main(["eval-extract", str(SAMPLE), "--ai", "openai"])
    with pytest.raises(SystemExit, match="is not a folder"):
        cli.main(["eval-extract", str(tmp_path / "nope")])
    (tmp_path / "only.txt").write_text("Posting", "utf-8")
    with pytest.raises(SystemExit, match="No labeled postings"):
        cli.main(["eval-extract", str(tmp_path)])
    assert "Skipping 1 postings with no labels" in capsys.readouterr().out
    cli.main(["eval-labels", str(tmp_path)])
    assert "Created 1 label files to fill in: only.json" in capsys.readouterr().out
    cli.main(["eval-labels", str(tmp_path)])
    assert "Every posting already has a label file." in capsys.readouterr().out


def test_no_ai_set_up_is_a_clear_error(one_ai, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    with pytest.raises(SystemExit, match="No AI is set up"):
        cli.main(["eval-extract", str(SAMPLE)])


def test_real_code_path_passes_the_pinned_date_into_the_prompt(monkeypatch):
    sent = []

    class Anthropic:
        def __init__(self, api_key):
            self.messages = types.SimpleNamespace(create=lambda **kw: (
                sent.append(kw), types.SimpleNamespace(content=[types.SimpleNamespace(
                    text='{"company": "Ridgeback Aerospace Systems LLC", "deadline": "2026-12-18", "type": "Seasonal"}')]))[1])

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Anthropic))
    cases = [c for c in evals.load_cases(SAMPLE)[0] if c.name.startswith("ridgeback")]
    result = evals.run(cases, dataclasses.replace(get_settings(), anthropic_api_key="k", openai_api_key=None), ["claude"])
    assert "today is 2026-12-14" in sent[0]["messages"][0]["content"]
    outcomes = result["providers"]["claude"]["cases"][0]["outcomes"]
    assert outcomes["company"] == "correct" and outcomes["deadline"] == "correct"
    assert outcomes["type"] == "missed"            # clean() drops the invalid "Seasonal", as the app would
