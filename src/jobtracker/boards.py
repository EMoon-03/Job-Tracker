"""Watch companies' public job boards: new postings that match your keywords go onto the wishlist,
and a posting that disappears is flagged on its card.

Three applicant-tracking systems publish a board as JSON without a key:

    greenhouse  https://boards-api.greenhouse.io/v1/boards/TOKEN/jobs?content=true
    lever       https://api.lever.co/v0/postings/TOKEN?mode=json
    ashby       https://api.ashbyhq.com/posting-api/job-board/TOKEN

TOKEN is the company's name in its board address (jobs.lever.co/TOKEN). `poll` is safe to run as
often as you like: it only adds what it hasn't seen, and one board failing doesn't stop the others.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from uuid import uuid4

import psycopg

from . import db
from .classify import role_similarity, same_company
from .models import ApplicationIn

POLL_LOCK_ID = 74_220_903
MAX_BYTES = 40_000_000          # a large company's board with descriptions runs to a few MB
MAX_NEW_PER_BOARD = 25          # per poll, so a loose keyword can't flood the wishlist
TIMEOUT = 30
TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
LABEL = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby"}
API = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{token}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{token}",
}
# Board addresses people paste, e.g. https://job-boards.greenhouse.io/acme/jobs/123
ADDRESS = (
    ("greenhouse", re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_.-]+)", re.I)),
    ("lever", re.compile(r"jobs(?:\.eu)?\.lever\.co/([A-Za-z0-9_.-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)", re.I)),
)


class BoardError(ValueError):
    """A problem the person can fix: an address that isn't a board, a board that doesn't exist."""


@dataclass(frozen=True)
class Posting:
    external_id: str
    title: str
    location: str = ""
    url: str = ""
    text: str = ""
    job_type: str = ""           # Internship / Full-time / ..., when the board says
    mode: str = ""               # Remote / Hybrid / On-site, when the board says


# ---------------------------------------------------------------- reading a board

def parse_address(text: str) -> tuple[str, str]:
    """(provider, token) from a pasted board address."""
    for provider, pattern in ADDRESS:
        m = pattern.search(text)
        if m:
            return provider, m.group(1)
    raise BoardError("That isn't a Greenhouse, Lever or Ashby board address. "
                     "Paste the address of the company's job list, such as https://jobs.lever.co/acme.")


def _plain(markup: str) -> str:
    """Readable text from a posting's HTML, which Greenhouse sends escaped."""
    text = html.unescape(markup or "")
    text = re.sub(r"(?i)<\s*(br|/p|/div|/li|/h[1-6]|/tr)\s*/?>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _job_type(*hints: str) -> str:
    blob = " ".join(h for h in hints if h).lower()
    if re.search(r"\bintern(ship)?s?\b|\bco-?op\b", blob):
        return "Internship"
    if re.search(r"part[- ]?time", blob):
        return "Part-time"
    if re.search(r"\bcontract(or)?\b|temporary", blob):
        return "Contract"
    return "Full-time" if re.search(r"full[- ]?time", blob) else ""


def _mode(*hints: str) -> str:
    blob = " ".join(h for h in hints if h).lower()
    return "Remote" if "remote" in blob else "Hybrid" if "hybrid" in blob else "On-site" if re.search(r"on-?site", blob) else ""


def parse(provider: str, data: object) -> list[Posting]:
    """The open postings in one board's JSON."""
    out = []
    if provider == "greenhouse":
        for j in (data or {}).get("jobs", []):
            out.append(Posting(str(j["id"]), j.get("title", "").strip(), (j.get("location") or {}).get("name", "") or "",
                               j.get("absolute_url", ""), _plain(j.get("content", "")), _job_type(j.get("title", ""))))
    elif provider == "lever":
        for j in data or []:
            cat = j.get("categories") or {}
            parts = [j.get("descriptionPlain", "")] + [f"{part.get('text', '')}\n{_plain(part.get('content', ''))}"
                                                        for part in j.get("lists") or []] + [j.get("additionalPlain", "")]
            out.append(Posting(str(j["id"]), j.get("text", "").strip(), cat.get("location", "") or "", j.get("hostedUrl", ""),
                               "\n\n".join(p.strip() for p in parts if p and p.strip()),
                               _job_type(cat.get("commitment", ""), j.get("text", "")),
                               _mode(j.get("workplaceType", ""), cat.get("location", ""))))
    elif provider == "ashby":
        for j in (data or {}).get("jobs", []):
            if j.get("isListed") is False:
                continue
            out.append(Posting(str(j["id"]), j.get("title", "").strip(), j.get("location", "") or "", j.get("jobUrl", ""),
                               (j.get("descriptionPlain") or _plain(j.get("descriptionHtml", ""))).strip(),
                               _job_type(j.get("employmentType", ""), j.get("title", "")),
                               _mode(j.get("workplaceType", ""), "remote" if j.get("isRemote") else "")))
    else:
        raise BoardError(f"Unknown board type {provider!r}")
    return [p for p in out if p.external_id and p.title]


def fetch(provider: str, token: str) -> list[Posting]:
    """Download and parse one board. Raises BoardError with a message fit to show."""
    if provider not in API or not TOKEN.match(token):
        raise BoardError("That board name isn't valid.")
    req = urllib.request.Request(API[provider].format(token=token),
                                 headers={"Accept": "application/json", "User-Agent": "jobtracker (personal job tracker)"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:   # noqa: S310 (fixed https hosts above)
            raw = res.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise BoardError(f"{LABEL[provider]} has no board named {token!r}. Check the name in the board's address.") from e
        raise BoardError(f"{LABEL[provider]} answered with an error ({e.code}). Try again later.") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise BoardError(f"Couldn't reach {LABEL[provider]}: {getattr(e, 'reason', e)}") from e
    if len(raw) > MAX_BYTES:
        raise BoardError("That board is too large to read.")
    try:
        return parse(provider, json.loads(raw))
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise BoardError(f"{LABEL[provider]} sent something unexpected for {token!r}.") from e


# ---------------------------------------------------------------- the watchlist

def keywords(text: str) -> list[str]:
    return [k for k in (part.strip().lower() for part in text.split(",")) if k]


def title_matches(title: str, words: list[str]) -> bool:
    """True when the title contains one of the keywords as whole words. No keywords means everything matches."""
    if not words:
        return True
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", title.lower()) for w in words)


def list_boards(conn: psycopg.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT b.*, count(p.*) FILTER (WHERE p.closed_on IS NULL) AS open,
                  count(p.*) FILTER (WHERE p.closed_on IS NULL AND p.matched) AS matching,
                  count(p.*) FILTER (WHERE p.application_id IS NOT NULL) AS added
           FROM watched_boards b LEFT JOIN board_postings p ON p.board_id = b.id
           GROUP BY b.id ORDER BY lower(b.company)""").fetchall()
    return [{"id": r["id"], "provider": r["provider"], "providerLabel": LABEL[r["provider"]], "token": r["token"],
             "company": r["company"], "keywords": r["keywords"], "open": r["open"], "matching": r["matching"],
             "added": r["added"], "error": r["last_error"],
             "polledAt": r["last_polled_at"].isoformat() if r["last_polled_at"] else None} for r in rows]


def add_board(conn: psycopg.Connection, provider: str, token: str, company: str, words: str) -> int:
    provider = provider.strip().lower()
    if provider not in API or not TOKEN.match(token):
        raise BoardError("Choose Greenhouse, Lever or Ashby, and give the company's name from the board address.")
    company = company.strip() or token.replace("-", " ").replace("_", " ").title()
    row = conn.execute(
        """INSERT INTO watched_boards (provider, token, company, keywords) VALUES (%s, %s, %s, %s)
           ON CONFLICT (provider, token) DO UPDATE SET company = EXCLUDED.company, keywords = EXCLUDED.keywords
           RETURNING id""", (provider, token, company, ", ".join(keywords(words)))).fetchone()
    return row["id"]


def remove_board(conn: psycopg.Connection, board_id: int) -> None:
    conn.execute("DELETE FROM watched_boards WHERE id = %s", (board_id,))


def _tracked(apps: list[dict], company: str, p: Posting) -> dict | None:
    """An application that is already this posting: same link, or same company and nearly the same title."""
    for a in apps:
        if p.url and a.get("url") and a["url"].rstrip("/") == p.url.rstrip("/"):
            return a
        if same_company(a.get("company", ""), company) and role_similarity(a.get("role", ""), p.title) >= 0.85:
            return a
    return None


def _apply(conn: psycopg.Connection, board: dict, postings: list[Posting], today: dt.date) -> dict:
    """Record what one board lists now. Returns counts and the names of the roles added."""
    words = keywords(board["keywords"])
    seen = {r["external_id"]: r for r in
            conn.execute("SELECT * FROM board_postings WHERE board_id = %s", (board["id"],))}
    apps = db.list_applications(conn)
    out = {"open": len(postings), "matching": 0, "added": [], "closed": [], "held": 0}
    for p in postings:
        matched = title_matches(p.title, words)
        out["matching"] += matched
        old = seen.pop(p.external_id, None)
        if old:
            conn.execute("""UPDATE board_postings SET title = %s, location = %s, url = %s, last_seen_on = %s,
                                   closed_on = NULL, matched = %s WHERE board_id = %s AND external_id = %s""",
                         (p.title, p.location, p.url, today, matched, board["id"], p.external_id))
            if old["closed_on"] and old["application_id"]:          # it came back
                conn.execute("UPDATE applications SET posting_closed_on = NULL WHERE id = %s", (old["application_id"],))
            continue
        app_id = None
        if matched:
            known = _tracked(apps, board["company"], p)
            if known:
                app_id = known["id"]
            elif len(out["added"]) < MAX_NEW_PER_BOARD:
                app_id = str(uuid4())
                data = ApplicationIn(
                    company=board["company"], role=p.title[:300], stage="wishlist", type=p.job_type, mode=p.mode,
                    location=p.location[:200], source=LABEL[board["provider"]] + " board", url=p.url[:2000],
                    posting=p.text[:30000], notes=f"Found on {board['company']}'s {LABEL[board['provider']]} board ({today}).",
                    events=[{"date": today, "kind": "note", "text": "Added from the job-board watch"}])
                db.upsert_application(conn, app_id, data)
                apps.append({"id": app_id, "company": data.company, "role": data.role, "url": data.url})
                out["added"].append(p.title)
            else:
                out["held"] += 1
                continue                                            # not recorded, so the next poll picks it up
        conn.execute("""INSERT INTO board_postings (board_id, external_id, title, location, url, first_seen_on,
                                                    last_seen_on, matched, application_id)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                     (board["id"], p.external_id, p.title, p.location, p.url, today, today, matched, app_id))
    for gone in seen.values():                                      # listed before, not any more
        if gone["closed_on"]:
            continue
        conn.execute("UPDATE board_postings SET closed_on = %s WHERE board_id = %s AND external_id = %s",
                     (today, board["id"], gone["external_id"]))
        if gone["application_id"]:
            done = conn.execute(
                """UPDATE applications SET posting_closed_on = %s
                   WHERE id = %s AND posting_closed_on IS NULL RETURNING stage""", (today, gone["application_id"])).fetchone()
            if done:
                conn.execute("""INSERT INTO application_events (application_id, occurred_on, kind, body, position)
                                SELECT %s, %s, 'note', 'Posting was taken down from the job board',
                                       COALESCE(max(position), 0) + 1 FROM application_events WHERE application_id = %s""",
                             (gone["application_id"], today, gone["application_id"]))
                out["closed"].append(gone["title"])
    return out


def poll(conn: psycopg.Connection, board_id: int | None = None, today: dt.date | None = None,
         fetcher=None) -> dict:
    """Check every watched board (or one). Each board is its own transaction."""
    fetcher = fetcher or fetch
    today = today or dt.date.today()
    got = conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (POLL_LOCK_ID,)).fetchone()["ok"]
    if not got:
        return {"busy": True, "boards": []}
    try:
        boards = conn.execute("SELECT * FROM watched_boards WHERE %s::bigint IS NULL OR id = %s ORDER BY id",
                              (board_id, board_id)).fetchall()
        results = []
        for b in boards:
            result = {"id": b["id"], "company": b["company"], "error": ""}
            try:
                postings = fetcher(b["provider"], b["token"])
                with conn.transaction():
                    result.update(_apply(conn, b, postings, today))
            except BoardError as e:
                result["error"] = str(e)
            conn.execute("UPDATE watched_boards SET last_polled_at = now(), last_error = %s WHERE id = %s",
                         (result["error"], b["id"]))
            results.append(result)
        return {"busy": False, "boards": results}
    finally:
        if conn.info.transaction_status == psycopg.pq.TransactionStatus.INERROR:
            conn.rollback()      # otherwise the unlock below would fail and the lock would outlive this call
        conn.execute("SELECT pg_advisory_unlock(%s)", (POLL_LOCK_ID,))
