"""`jobtracker` command: run the server, install it as a login service, import, sync, back up."""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
import subprocess
import sys
import threading
import webbrowser

from .config import get_settings


def main(argv: list[str] | None = None) -> None:
    s = get_settings()
    p = argparse.ArgumentParser(prog="jobtracker", description="Local job application tracker")
    sub = p.add_subparsers(dest="cmd")

    serve = sub.add_parser("serve", help="run the web app (default)")
    serve.add_argument("--host", default=s.host)
    serve.add_argument("--port", type=int, default=s.port)
    serve.add_argument("--open", action="store_true", help="open the tracker in your browser")
    serve.add_argument("--reload", action="store_true", help="auto-reload on code changes (dev)")

    sub.add_parser("migrate", help="create/upgrade the database tables")

    backup = sub.add_parser("backup", help="dump the database to a .sql file with pg_dump")
    backup.add_argument("-o", "--output", help="file to write (default: jobtracker-YYYY-MM-DD.sql)")

    imp = sub.add_parser("import-json", help="import applications (with timelines) from a JSON file")
    imp.add_argument("file", help="a JSON array of applications in the tracker's format")

    gs = sub.add_parser("sync-gmail", help="pull new application emails from Gmail (needs GMAIL_* in .env)")
    gs.add_argument("--since", help="scan mail from this date (YYYY-MM-DD); default: since the last sync")

    sub.add_parser("watch-poll", help="check every watched job board now (the running app does this on its own)")

    ev = sub.add_parser("eval-extract", help="measure 'Fill from a job posting' against hand-labeled postings")
    ev.add_argument("folder", help="folder of name.txt postings with name.json labels (see evals/README.md)")
    ev.add_argument("--ai", action="append", choices=["claude", "openai"],
                    help="which AI to test; repeat for both (default: every one that has a key)")
    ev.add_argument("--out", help="where to write the report (default: a results folder beside the test set)")
    ev.add_argument("--limit", type=int, help="only run the first N postings (a cheap trial run)")
    el = sub.add_parser("eval-labels", help="create a blank label file for every posting that has none")
    el.add_argument("folder", help="folder of name.txt postings")
    em = sub.add_parser("eval-email", help="measure the Gmail sync's email sorting against labeled emails")
    em.add_argument("folder", help="folder of ID.json emails with a labels.csv (see evals/README.md)")
    em.add_argument("--min-accuracy", type=float, metavar="PCT", help="exit with an error below this accuracy, e.g. 90")
    em.add_argument("--min-macro-f1", type=float, metavar="PCT", help="exit with an error below this macro F1")
    ef = sub.add_parser("eval-email-fetch", help="download your job emails into a folder to label (needs GMAIL_* in .env)")
    ef.add_argument("folder", help="where to put them, e.g. evals/emails (kept out of git)")
    ef.add_argument("--since", help="fetch mail from this date (YYYY-MM-DD); default: the last 180 days")
    ef.add_argument("--limit", type=int, default=600, help="most emails to fetch (default 600)")

    inst = sub.add_parser("install", help="run in the background, start on login, add a launcher entry")
    inst.add_argument("--no-start", action="store_true", help="set it up but don't start it now")
    sub.add_parser("restart", help="restart the background app (after editing settings or updating)")
    sub.add_parser("uninstall", help="stop the background app and remove the login entry (keeps settings and data)")

    args = p.parse_args(argv)
    cmd = args.cmd or "serve"

    if cmd == "install":
        from .install import install
        for m in install(s, start=not args.no_start):
            print(m)
        return

    if cmd == "uninstall":
        from .install import uninstall
        for m in uninstall():
            print(m)
        return

    if cmd == "restart":
        from .install import restart
        for m in restart(s):
            print(m)
        return

    if cmd in ("eval-extract", "eval-labels"):
        _evaluate(cmd, args, s)
        return

    if cmd in ("eval-email", "eval-email-fetch"):
        _evaluate_email(cmd, args, s)
        return

    if cmd != "backup":
        from .install import ensure_database
        if ensure_database(s.database_url):
            print("Created the database.")

    if cmd == "watch-poll":
        from . import boards, db
        pool = db.make_pool(s.database_url)
        with pool.connection() as conn:
            db.migrate(conn)
            result = boards.poll(conn)
        if result["busy"]:
            sys.exit("A job-board check is already running.")
        for b in result["boards"]:
            print(f"{b['company']}: " + (b["error"] or f"{b['open']} open, {b['matching']} match your keywords, "
                  f"{len(b['added'])} added to the wishlist, {len(b['closed'])} taken down"
                  + (f", {b['held']} more will be added next time" if b["held"] else "")))
        if not result["boards"]:
            print("No job boards are watched yet. Add one from the app: Watchlist.")
        return

    if cmd == "sync-gmail":
        from . import db, gmail_sync
        since = None
        if args.since:
            try:
                since = dt.date.fromisoformat(args.since)
            except ValueError:
                sys.exit("--since must look like 2026-11-01")
        pool = db.make_pool(s.database_url)
        try:
            with pool.connection() as conn:
                db.migrate(conn)
                r = gmail_sync.sync(conn, s, since=since)
        except gmail_sync.GmailError as e:
            sys.exit(str(e))
        finally:
            pool.close()
        print(f"Scanned {r['scanned']} new emails since {r['since']}.")
        for label, items in (("Added", r["created"]), ("To review in the app", r["suggested"]), ("Noted", r["noted"])):
            if items:
                print(f"{label}:")
                for it in items:
                    print(f"  • {it}")
        if not (r["created"] or r["suggested"] or r["noted"]):
            print("Nothing new.")
        return

    if cmd == "import-json":
        import json
        from pathlib import Path

        from pydantic import TypeAdapter, ValidationError

        from . import db
        from .models import BulkItem
        try:
            items = TypeAdapter(list[BulkItem]).validate_python(json.loads(Path(args.file).read_text("utf-8")))
        except (OSError, json.JSONDecodeError, ValidationError) as e:
            sys.exit(f"Couldn't read {args.file}: {e}")
        pool = db.make_pool(s.database_url)
        with pool.connection() as conn:
            db.migrate(conn)
            result = db.bulk_import(conn, items)
        pool.close()
        print(f"Imported {result['created']} applications; skipped {result['skipped']} already tracked.")
        return

    if cmd == "migrate":
        from . import db
        pool = db.make_pool(s.database_url)
        with pool.connection() as conn:
            done = db.migrate(conn)
        pool.close()
        print("Applied: " + ", ".join(done) if done else "Database is up to date.")
        return

    if cmd == "backup":
        pg_dump = _find_pg_dump()
        if not pg_dump:
            sys.exit("pg_dump not found; install the PostgreSQL client tools.")
        out = args.output or f"jobtracker-{dt.date.today().isoformat()}.sql"
        subprocess.run([pg_dump, "--no-owner", "--file", out, s.database_url], check=True)
        print(f"Wrote {out}")
        return

    import uvicorn

    host = getattr(args, "host", s.host)
    port = getattr(args, "port", s.port)
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}"
    print(f"Job Tracker running at {url}  (Ctrl+C to stop)")
    if getattr(args, "open", False):
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run("jobtracker.main:app", host=host, port=port,
                reload=getattr(args, "reload", False), log_level="warning")


def _evaluate(cmd: str, args: argparse.Namespace, s) -> None:
    """`eval-labels` and `eval-extract`: neither needs the database."""
    import dataclasses
    from pathlib import Path

    from . import evals, extract
    folder = Path(args.folder)
    try:
        if cmd == "eval-labels":
            made = evals.write_label_templates(folder)
            print(f"Created {len(made)} label files to fill in: " + ", ".join(made) if made
                  else "Every posting already has a label file.")
            return
        cases, unlabeled = evals.load_cases(folder)
    except evals.EvalError as e:
        sys.exit(str(e))
    if unlabeled:
        print(f"Skipping {len(unlabeled)} postings with no labels (run `jobtracker eval-labels {folder}`): "
              + ", ".join(unlabeled))
    cases = cases[:args.limit] if args.limit else cases
    if not cases:
        sys.exit(f"No labeled postings in {folder}. Each posting needs name.txt and name.json.")
    ready = [n for n in (args.ai or list(extract.PROVIDERS))
             if extract.provider(dataclasses.replace(s, ai_provider=n))]
    for n in args.ai or []:
        if n not in ready:
            sys.exit(f"{extract.PROVIDERS[n][1]} isn't set up: add its API key and install its extra (see README).")
    if not ready:
        sys.exit("No AI is set up. Add ANTHROPIC_API_KEY or OPENAI_API_KEY and install that extra (see README).")
    result = evals.run(cases, s, ready, progress=lambda m: print(f"  {m}", file=sys.stderr))
    raw, md = evals.save(result, Path(args.out) if args.out else folder.resolve().parent / "results")
    print(evals.report(result, misses=False))
    print(f"Full report with every miss: {md}\nRaw outcomes: {raw}")


def _evaluate_email(cmd: str, args: argparse.Namespace, s) -> None:
    """`eval-email-fetch` and `eval-email`: neither needs the database."""
    import datetime as dt
    from pathlib import Path

    from . import email_evals, evals
    folder = Path(args.folder)
    if cmd == "eval-email-fetch":
        from . import gmail_sync, harper
        try:
            since = dt.date.fromisoformat(args.since) if args.since else dt.date.today() - dt.timedelta(days=180)
        except ValueError:
            sys.exit("--since takes a date like 2026-08-01")
        try:
            mails = gmail_sync.fetch_mail(s, since, known=set(), limit=args.limit)
        except gmail_sync.GmailError as e:
            sys.exit(str(e))
        # Harper digests and your own sent mail never reach the rules, so they don't belong in the test set.
        written, added = email_evals.save_fetched(folder, mails, skip=(harper.HARPER_DOMAIN, s.gmail_address or ""))
        print(f"Saved {written} emails to {folder}; {added} new rows in {folder / email_evals.LABELS_FILE} to label.\n"
              f"These are your real emails: keep the folder out of git (evals/emails/ already is).")
        return
    try:
        emails, unlabeled, missing = email_evals.load_emails(folder)
    except evals.EvalError as e:
        sys.exit(str(e))
    if unlabeled:
        print(f"Skipping {len(unlabeled)} emails with no label yet.", file=sys.stderr)
    if missing:
        print(f"Skipping {len(missing)} labeled emails with no ID.json "
              f"(run `jobtracker eval-email-fetch {folder}`).", file=sys.stderr)
    if not emails:
        sys.exit(f"No labeled emails in {folder}.")
    result = email_evals.run(emails)
    summary = email_evals.summarize(result)
    full = folder / "report.md"
    full.write_text(email_evals.report(result, summary), encoding="utf-8")
    print(email_evals.report(result, summary, misses=False))
    print(f"Full report with every miss (it quotes subject lines): {full}")
    for name, floor, got in (("accuracy", args.min_accuracy, summary["accuracy"]),
                             ("macro F1", args.min_macro_f1, summary["macro_f1"])):
        if floor is not None and 100 * got < floor:
            sys.exit(f"{name} {100 * got:.1f}% is below the required {floor:g}%")


def _find_pg_dump() -> str | None:
    """pg_dump on PATH, or (Windows) the newest one under Program Files, where the installer puts it."""
    found = shutil.which("pg_dump")
    if found or sys.platform != "win32":
        return found
    import glob
    import os
    root = os.environ.get("ProgramFiles", r"C:\Program Files")
    hits = glob.glob(os.path.join(root, "PostgreSQL", "*", "bin", "pg_dump.exe"))
    return max(hits, key=lambda h: int(h.split(os.sep)[-3]) if h.split(os.sep)[-3].isdigit() else 0) if hits else None


def background() -> None:
    """Entry point for `jobtracker-bg`, which has no console window on Windows: write output to a log file."""
    from .install import log_path
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    out = open(log, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives as long as the process
    sys.stdout = sys.stderr = out
    print(f"--- started {dt.datetime.now():%Y-%m-%d %H:%M:%S}")
    main(sys.argv[1:] or ["serve"])


if __name__ == "__main__":
    main()
