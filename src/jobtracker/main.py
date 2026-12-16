"""FastAPI app: JSON API under /api, the tracker UI at /."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import json
import logging
import secrets
from contextlib import asynccontextmanager, suppress
from importlib import resources
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import boards, db, demo, extract, gmail_sync, ics, match, stats
from .config import Settings, get_settings
from .models import ApplicationIn, BoardIn, BulkItem, ExtractIn, GmailSyncIn, ResumeIn

log = logging.getLogger("jobtracker")

DEMO_RESET_SECONDS = 60 * 60
WATCH_CHECK_SECONDS = 15 * 60       # how often the running app looks for a job board that is due
DEMO_MAX_APPLICATIONS = 150
MAX_BODY_BYTES = 10_000_000         # local use: big JSON imports are fine
DEMO_MAX_BODY_BYTES = 100_000


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = db.make_pool(settings.database_url)
        with pool.connection() as conn:
            db.migrate(conn)
            if settings.demo_mode:
                demo.reset(conn)
        app.state.pool = pool
        resetter = asyncio.create_task(_reset_demo_forever(pool)) if settings.demo_mode else None
        watcher = (asyncio.create_task(_watch_boards_forever(pool))
                   if settings.watch_hours > 0 and not settings.demo_mode else None)
        try:
            yield
        finally:
            for task in (resetter, watcher):
                if task:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            pool.close()

    async def _watch_boards_forever(pool):
        """Re-check watched job boards once they are `watch_hours` old. Errors are logged, never fatal."""
        await asyncio.sleep(60)                        # let the app finish starting
        while True:
            try:
                await asyncio.to_thread(_poll_due_boards, pool)
            except Exception:
                log.exception("job-board check failed")
            await asyncio.sleep(WATCH_CHECK_SECONDS)

    def _poll_due_boards(pool):
        with pool.connection() as c:
            due = c.execute(
                """SELECT id FROM watched_boards
                   WHERE last_polled_at IS NULL OR last_polled_at < now() - make_interval(secs => %s)""",
                (settings.watch_hours * 3600,)).fetchall()
            for row in due:
                boards.poll(c, board_id=row["id"])

    async def _reset_demo_forever(pool):
        while True:
            await asyncio.sleep(DEMO_RESET_SECONDS)
            try:
                await asyncio.to_thread(_reset_once, pool)
            except Exception:  # keep the loop alive; the next tick retries
                log.exception("demo reset failed")

    def _reset_once(pool):
        with pool.connection() as conn:
            demo.reset(conn)

    app = FastAPI(title="Job Tracker", version="0.2.0", lifespan=lifespan,
                  docs_url=None if settings.demo_mode else "/docs", redoc_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Optional password (HTTP Basic auth) for hosting your own tracker. Health checks stay open.
        if settings.password and request.url.path != "/api/health":
            if not _password_ok(request.headers.get("authorization", ""), settings.password):
                return PlainTextResponse("Password required", status_code=401,
                                         headers={"WWW-Authenticate": 'Basic realm="Job Tracker", charset="UTF-8"'})
        limit = DEMO_MAX_BODY_BYTES if settings.demo_mode else MAX_BODY_BYTES
        try:
            size = int(request.headers.get("content-length") or 0)
        except ValueError:
            size = 0
        if size > limit:
            return JSONResponse({"detail": "Request is too large"}, status_code=413)
        return await call_next(request)

    def no_demo(what: str):
        if settings.demo_mode:
            raise HTTPException(403, f"{what} is turned off in the demo.")

    def conn():
        with app.state.pool.connection() as c:
            yield c

    @app.get("/api/health")
    def health(c=Depends(conn)):
        c.execute("SELECT 1")
        return {"ok": True}

    @app.get("/api/config")
    def config():
        return {"extract": not settings.demo_mode and extract.is_available(settings),
                "ai": None if settings.demo_mode else extract.provider_label(settings),
                "demo": settings.demo_mode, "repoUrl": settings.repo_url,
                "demoResetMinutes": DEMO_RESET_SECONDS // 60 if settings.demo_mode else None}

    @app.get("/api/applications")
    def list_applications(c=Depends(conn)):
        return db.list_applications(c)

    @app.get("/api/applications/{app_id}")
    def get_application(app_id: UUID, c=Depends(conn)):
        app_ = db.get_application(c, app_id)
        if not app_:
            raise HTTPException(404, "Application not found")
        return app_

    @app.put("/api/applications/{app_id}")
    def put_application(app_id: UUID, body: ApplicationIn, c=Depends(conn)):
        if settings.demo_mode and not db.get_application(c, app_id):
            n = c.execute("SELECT count(*) AS n FROM applications").fetchone()["n"]
            if n >= DEMO_MAX_APPLICATIONS:
                raise HTTPException(403, f"The demo holds at most {DEMO_MAX_APPLICATIONS} applications. It resets every hour.")
        return db.save_application(c, app_id, body)

    @app.delete("/api/applications/{app_id}", status_code=204)
    def delete_application(app_id: UUID, c=Depends(conn)):
        db.delete_application(c, app_id)
        return Response(status_code=204)

    @app.post("/api/applications/bulk")
    def bulk(items: list[BulkItem], c=Depends(conn)):
        if len(items) > 5000:
            raise HTTPException(413, "Import at most 5000 rows at a time")
        if settings.demo_mode:
            n = c.execute("SELECT count(*) AS n FROM applications").fetchone()["n"]
            if n + len(items) > DEMO_MAX_APPLICATIONS:
                raise HTTPException(403, f"The demo holds at most {DEMO_MAX_APPLICATIONS} applications. It resets every hour.")
        return db.bulk_import(c, items)

    @app.post("/api/extract")
    def extract_posting(body: ExtractIn):
        no_demo("Filling from a posting")
        try:
            return extract.extract_posting(body.text, settings)
        except extract.ExtractUnavailable as e:
            raise HTTPException(503, str(e)) from e
        except Exception as e:  # network/API/parse problems
            raise HTTPException(502, f"Couldn't read that posting: {e}") from e

    # ---- resume match (pgvector + an embedding model; all optional) ----
    @app.get("/api/match/status")
    def match_status(c=Depends(conn)):
        if settings.demo_mode:
            return {"available": False, "reason": "The resume match is turned off in the demo.", "model": ""}
        return match.status(c, settings)

    @app.get("/api/resumes")
    def list_resumes(c=Depends(conn)):
        return match.list_resumes(c)

    @app.put("/api/resumes")
    def put_resume(body: ResumeIn, c=Depends(conn)):
        no_demo("Saving a resume")
        match.save_resume(c, body.name, body.text)
        return match.list_resumes(c)

    @app.delete("/api/resumes", status_code=204)
    def delete_resume(name: str, c=Depends(conn)):
        no_demo("Deleting a resume")
        match.delete_resume(c, name)
        return Response(status_code=204)

    @app.get("/api/applications/{app_id}/match")
    def match_application(app_id: UUID, resume: str, c=Depends(conn)):
        no_demo("The resume match")
        try:
            return match.fit(c, settings, str(app_id), resume)
        except LookupError as e:
            raise HTTPException(404, "Application not found") from e
        except match.MatchError as e:
            raise HTTPException(409, str(e)) from e
        except Exception as e:  # the model couldn't be downloaded, the API refused, ...
            log.exception("resume match failed")
            raise HTTPException(502, f"The embedding model failed: {type(e).__name__}: {e}") from e

    # ---- calendar files ----
    def _ics(text: str, name: str) -> Response:
        return Response(text, media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/calendar.ics")
    def calendar_file(c=Depends(conn)):
        """Every open application's next step and apply-by date, from 30 days ago onward."""
        since = dt.date.today() - dt.timedelta(days=30)
        return _ics(ics.calendar(db.list_applications(c), since=since), "job-tracker.ics")

    @app.get("/api/applications/{app_id}/calendar.ics")
    def application_calendar_file(app_id: UUID, c=Depends(conn)):
        app_ = db.get_application(c, app_id)
        if not app_:
            raise HTTPException(404, "Application not found")
        if not ics.events_for(app_):
            raise HTTPException(404, "This application has no dated next step or deadline to export.")
        return _ics(ics.calendar([app_]), "job-tracker-event.ics")

    @app.get("/api/stats/stages")
    def stage_times(c=Depends(conn)):
        return stats.stage_times(c)

    @app.get("/api/stats/flow")
    def stage_flow(request: Request, c=Depends(conn)):
        """The Sankey numbers. The page asks again every half minute while Stats is open, quoting the
        tag of the copy it already has; if nothing changed the answer is an empty 304."""
        body = json.dumps(stats.flow(c), separators=(",", ":")).encode()
        tag = f'"{hashlib.blake2b(body, digest_size=8).hexdigest()}"'
        headers = {"ETag": tag, "Cache-Control": "no-cache"}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="application/json", headers=headers)

    # ---- job-board watch (public Greenhouse, Lever and Ashby boards) ----
    @app.get("/api/boards")
    def list_boards(c=Depends(conn)):
        return boards.list_boards(c)

    @app.post("/api/boards")
    def add_board(body: BoardIn, c=Depends(conn)):
        no_demo("Watching a job board")
        try:
            provider, token = boards.parse_address(body.url) if body.url.strip() else (body.provider, body.token.strip())
            boards.fetch(provider.strip().lower(), token)            # fail now if there is no such board
            board_id = boards.add_board(c, provider, token, body.company, body.keywords)
        except boards.BoardError as e:
            raise HTTPException(422, str(e)) from e
        c.commit()
        result = boards.poll(c, board_id=board_id)
        return {"boards": boards.list_boards(c), "result": (result["boards"] or [None])[0]}

    @app.delete("/api/boards/{board_id}", status_code=204)
    def remove_board(board_id: int, c=Depends(conn)):
        no_demo("Changing the watchlist")
        boards.remove_board(c, board_id)
        return Response(status_code=204)

    @app.post("/api/boards/poll")
    def poll_boards(c=Depends(conn)):
        no_demo("Checking job boards")
        result = boards.poll(c)
        if result["busy"]:
            raise HTTPException(409, "A job-board check is already running.")
        return {"boards": boards.list_boards(c), "results": result["boards"]}

    # ---- Gmail sync (IMAP + app password) ----
    @app.get("/api/gmail/status")
    def gmail_status(c=Depends(conn)):
        st = gmail_sync.status(c, settings)
        if settings.demo_mode:  # show the Gmail panel with sample suggestions, never touch real mail
            st.update(configured=True, address="demo@example.com", demo=True)
        return st

    @app.post("/api/gmail/sync")
    def gmail_sync_now(body: GmailSyncIn | None = None, c=Depends(conn)):
        if settings.demo_mode:
            return demo.fake_sync_result()
        try:
            return gmail_sync.sync(c, settings, since=body.since if body else None)
        except gmail_sync.GmailError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/gmail/suggestions")
    def gmail_suggestions(c=Depends(conn)):
        return gmail_sync.pending_suggestions(c)

    @app.post("/api/gmail/suggestions/{sid}/{action}")
    def gmail_resolve(sid: int, action: str, c=Depends(conn)):
        if action not in ("accept", "dismiss"):
            raise HTTPException(404, "Unknown action")
        out = gmail_sync.resolve_suggestion(c, sid, accept=action == "accept")
        if out is None:
            raise HTTPException(404, "That suggestion was already handled")
        return out

    static_dir = resources.files("jobtracker") / "static"
    app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="ui")
    return app


def _password_ok(header: str, password: str) -> bool:
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic" or not value:
        return False
    try:
        _user, _, given = base64.b64decode(value).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return secrets.compare_digest(given.encode(), password.encode())


app = create_app()
