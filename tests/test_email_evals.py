"""The email-sorting eval: loading a labeled set, the arithmetic, the report and the two commands."""

import csv
import datetime as dt
import shutil
from pathlib import Path

import pytest

from jobtracker import cli, email_evals, evals, gmail_sync

SAMPLE = Path(__file__).resolve().parent.parent / "evals" / "sample-emails"


def _result(pairs):
    """A result built from (expected, predicted) pairs."""
    return {"ran_at": "2026-12-16T10:00:00", "emails": len(pairs), "cases": [
        {"id": str(i), "date": "2026-12-01", "subject": f"secret subject {i}", "expected": e, "predicted": p}
        for i, (e, p) in enumerate(pairs)]}


def _mail(mid, addr, subject, body="body text", day=1):
    return gmail_sync.Mail(gm_msgid=str(mid), thread_id=str(mid), sender_name="Sender", sender_addr=addr,
                           received_at=dt.datetime(2026, 11, day, 15, 0, tzinfo=dt.UTC), subject=subject, body=body)


def test_sample_set_loads_and_every_label_is_a_known_kind():
    emails, unlabeled, missing = email_evals.load_emails(SAMPLE)
    assert len(emails) >= 25 and not unlabeled and not missing
    assert {e.label for e in emails} == set(email_evals.KINDS)      # at least one example of every kind


def test_precision_recall_and_macro_f1():
    pairs = ([("applied", "applied")] * 3 + [("applied", "other")]          # recall 3/4
             + [("rejected", "rejected")] * 2 + [("other", "rejected")] * 2    # precision 2/4
             + [("other", "other")] * 2)
    s = email_evals.summarize(_result(pairs))
    assert (s["emails"], s["correct"], s["accuracy"]) == (10, 7, 0.7)
    assert s["kinds"]["applied"]["precision"] == 1.0 and s["kinds"]["applied"]["recall"] == 0.75
    assert s["kinds"]["rejected"]["precision"] == 0.5 and s["kinds"]["rejected"]["recall"] == 1.0
    assert s["kinds"]["other"]["precision"] == pytest.approx(2 / 3) and s["kinds"]["other"]["recall"] == 0.5
    f1 = [6 / 7, 2 / 3, 4 / 7]                                               # applied, rejected, other
    assert s["macro_f1"] == pytest.approx(sum(f1) / 3)
    assert s["confusion"] == [(("other", "rejected"), 2), (("applied", "other"), 1)]
    assert "interview" not in s["kinds"]                                     # never labeled, never predicted
    lo, hi = s["interval"]
    assert 0 <= lo <= 0.7 <= hi <= 1


def test_a_kind_that_is_only_ever_predicted_has_no_recall_and_stays_out_of_macro_f1():
    s = email_evals.summarize(_result([("other", "offer"), ("applied", "applied")]))
    offer = s["kinds"]["offer"]
    assert (offer["emails"], offer["precision"], offer["recall"], offer["f1"]) == (0, 0.0, None, None)
    assert s["macro_f1"] == pytest.approx((1.0 + 0.0) / 2)                   # applied and other only


def test_the_short_report_quotes_nothing_from_the_emails():
    result = _result([("applied", "other"), ("other", "other")])
    short, full = email_evals.report(result, misses=False), email_evals.report(result)
    assert "secret subject" not in short and "| applied * | 1 |" in short
    assert "secret subject 0" in full and "secret subject 1" not in full     # only the miss is listed


def test_load_reports_problems_a_person_can_fix(tmp_path):
    with pytest.raises(evals.EvalError, match="is not a folder"):
        email_evals.load_emails(tmp_path / "nope")
    with pytest.raises(evals.EvalError, match="missing or empty"):
        email_evals.load_emails(tmp_path)
    (tmp_path / "labels.csv").write_text("id,label\n1,applied\n2,maybe\n")
    with pytest.raises(evals.EvalError, match="line 3: label 'maybe'"):
        email_evals.load_emails(tmp_path)
    (tmp_path / "labels.csv").write_text("id,label\n1,applied\n1,other\n")
    with pytest.raises(evals.EvalError, match="appears twice"):
        email_evals.load_emails(tmp_path)
    (tmp_path / "labels.csv").write_text("id,label\n1,Applied\n2,\n")          # case is forgiven; blank = not yet labeled
    assert email_evals.load_emails(tmp_path) == ([], ["2"], ["1"])


def test_fetching_keeps_existing_labels_and_adds_blank_rows(tmp_path):
    (tmp_path / "labels.csv").write_text("id,label,note\n10,rejected,checked by hand\n")
    mails = [_mail(10, "jobs@acme.example", "Update on your application", day=3),
             _mail(11, "jobs@acme.example", "Thanks for applying", day=5),
             _mail(12, "digest@matchharper.com", "Roles for you"),
             _mail(13, "me@example.com", "Re: my own note")]
    assert email_evals.save_fetched(tmp_path, mails, skip=("matchharper.com", "me@example.com", "")) == (2, 1)
    with (tmp_path / "labels.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert [(r["id"], r["label"], r["note"]) for r in rows] == [("10", "rejected", "checked by hand"), ("11", "", "")]
    assert rows[1]["subject"] == "Thanks for applying" and rows[1]["date"] == "2026-11-05"
    assert not (tmp_path / "12.json").exists() and not (tmp_path / "13.json").exists()
    emails, unlabeled, missing = email_evals.load_emails(tmp_path)
    assert [e.id for e in emails] == ["10"] and unlabeled == ["11"] and not missing
    assert emails[0].from_addr == "jobs@acme.example" and emails[0].body == "body text"


def test_cli_scores_the_sample_set_and_enforces_a_floor(tmp_path, capsys):
    folder = tmp_path / "set"
    shutil.copytree(SAMPLE, folder)
    cli.main(["eval-email", str(folder), "--min-accuracy", "50"])
    out = capsys.readouterr().out
    assert "labeled emails." in out and "| rejected |" in out and "## Every miss" not in out
    assert "## Every miss" in (folder / "report.md").read_text()
    with pytest.raises(SystemExit, match="accuracy .* is below the required 100%"):
        cli.main(["eval-email", str(folder), "--min-accuracy", "100"])
    with pytest.raises(SystemExit, match="is not a folder"):
        cli.main(["eval-email", str(tmp_path / "nope")])


def test_cli_fetch_uses_the_gmail_sync_and_explains_missing_setup(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(gmail_sync, "fetch_mail", lambda s, since, known, limit: [_mail(21, "jobs@acme.example", "Hi")])
    cli.main(["eval-email-fetch", str(tmp_path / "mine"), "--since", "2026-08-01"])
    assert "Saved 1 emails" in capsys.readouterr().out and (tmp_path / "mine" / "21.json").is_file()

    def no_setup(*a, **k):
        raise gmail_sync.GmailError("Gmail isn't set up.")
    monkeypatch.setattr(gmail_sync, "fetch_mail", no_setup)
    with pytest.raises(SystemExit, match="Gmail isn't set up"):
        cli.main(["eval-email-fetch", str(tmp_path / "mine")])
    with pytest.raises(SystemExit, match="--since takes a date"):
        cli.main(["eval-email-fetch", str(tmp_path / "mine"), "--since", "August"])
