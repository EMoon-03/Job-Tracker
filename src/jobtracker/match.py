"""Compare a resume with a posting: a similarity score, the skills the posting asks for that the
resume doesn't mention, and the roles you already track that are most like this one.

Texts are turned into vectors by an embedding model and stored in PostgreSQL with the pgvector
extension, which also does the nearest-neighbour search. Two models are supported:

  local   fastembed running BAAI/bge-small-en-v1.5 on this machine (pip extra: match). No key, nothing leaves.
  openai  text-embedding-3-small through the API (pip extra: openai, plus OPENAI_API_KEY).

Everything here is optional. Without pgvector or without a model the tracker works as before and
`status()` says what is missing.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable
from typing import TYPE_CHECKING

import psycopg

from . import skills

if TYPE_CHECKING:
    from .config import Settings

LOCAL_MODEL = "BAAI/bge-small-en-v1.5"
OPENAI_MODEL = "text-embedding-3-small"
CHUNK_WORDS = 180          # the local model reads about 512 tokens at a time; longer texts are averaged
MAX_CHUNKS = 24
SIMILAR = 5

Embed = Callable[[list[str]], list[list[float]]]

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS embeddings (
    kind          text NOT NULL CHECK (kind IN ('posting', 'resume')),
    ref           text NOT NULL,               -- an application id or a resume name
    model         text NOT NULL,               -- vectors from different models can't be compared
    content_hash  text NOT NULL,               -- of the text that was embedded, to notice edits
    embedding     vector NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, ref, model)
);
"""


class MatchError(RuntimeError):
    """Something the person can fix: a missing extension, package, key, posting text or resume."""


# ---------------------------------------------------------------- setup

def ensure_schema(conn: psycopg.Connection) -> str:
    """Create the extension and table if they aren't there. Returns "" on success, else what to do."""
    try:
        with conn.transaction():
            conn.execute(SCHEMA)
        return ""
    except (psycopg.errors.FeatureNotSupported, psycopg.errors.UndefinedFile):
        return ("PostgreSQL doesn't have the pgvector extension installed. Install it "
                "(Arch/CachyOS: `sudo pacman -S pgvector`; Debian/Ubuntu: `sudo apt install postgresql-NN-pgvector`; "
                "Docker: already included), then try again.")
    except psycopg.errors.InsufficientPrivilege:
        return ("pgvector is installed, but this database user may not enable it. Run once as a PostgreSQL "
                "superuser: `psql -d jobtracker -c 'CREATE EXTENSION vector'`.")


_local_models: dict[str, object] = {}


def _local(model: str) -> Embed:
    def embed(texts: list[str]) -> list[list[float]]:
        if model not in _local_models:
            from fastembed import TextEmbedding  # imported on first use: an optional, large dependency
            _local_models[model] = TextEmbedding(model_name=model)     # downloads the model on first use
        return [[float(x) for x in v] for v in _local_models[model].embed(texts)]
    return embed


def _openai(model: str, key: str) -> Embed:
    def embed(texts: list[str]) -> list[list[float]]:
        from openai import OpenAI
        out = OpenAI(api_key=key).embeddings.create(model=model, input=texts)
        return [d.embedding for d in sorted(out.data, key=lambda d: d.index)]
    return embed


def _installed(module: str) -> bool:
    from importlib.util import find_spec
    return find_spec(module) is not None


def embedder(settings: Settings) -> tuple[str, Embed]:
    """The model to use, as (name, function). Raises MatchError when none is set up."""
    want = settings.embed_provider
    if want not in ("", "local", "openai"):
        raise MatchError(f"JOBTRACKER_EMBED is {want!r}; use local or openai.")
    if want in ("", "local") and _installed("fastembed"):
        model = settings.embed_model or LOCAL_MODEL
        return f"local:{model}", _local(model)
    if want == "local":
        raise MatchError("The local embedding model isn't installed. Run: uv tool install '.[match]' "
                         "(or `uv sync --extra match` in a checkout).")
    if settings.openai_api_key and _installed("openai"):
        model = settings.embed_model or OPENAI_MODEL
        return f"openai:{model}", _openai(model, settings.openai_api_key)
    if want == "openai":
        raise MatchError("OpenAI embeddings need OPENAI_API_KEY and the openai extra: uv tool install '.[openai]'.")
    raise MatchError("No embedding model is set up. Install the local one with: uv tool install '.[match]' "
                     "or set OPENAI_API_KEY (and install the openai extra) to use OpenAI's.")


def status(conn: psycopg.Connection, settings: Settings) -> dict:
    """Whether the match can run, and if not, why. Never raises."""
    problem = ensure_schema(conn)
    model = ""
    if not problem:
        try:
            model, _ = embedder(settings)
        except MatchError as e:
            problem = str(e)
    return {"available": not problem, "reason": problem, "model": model}


# ---------------------------------------------------------------- vectors

def chunks(text: str) -> list[str]:
    words = text.split()
    return [" ".join(words[i:i + CHUNK_WORDS]) for i in range(0, len(words), CHUNK_WORDS)][:MAX_CHUNKS]


def embed_text(text: str, embed: Embed) -> list[float]:
    """One unit-length vector for a text of any length: the average of its chunks' vectors."""
    vectors = embed(chunks(text))
    mean = [sum(col) / len(vectors) for col in zip(*vectors, strict=True)]
    norm = math.sqrt(sum(x * x for x in mean)) or 1.0
    return [x / norm for x in mean]


def _literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"


def _hash(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()[:32]


def sync(conn: psycopg.Connection, model: str, embed: Embed) -> int:
    """Embed every posting and resume whose text is new or has changed. Returns how many were embedded."""
    wanted = [("posting", str(r["id"]), r["posting"]) for r in
              conn.execute("SELECT id, posting FROM applications WHERE btrim(posting) <> ''")]
    wanted += [("resume", r["name"], r["body"]) for r in conn.execute("SELECT name, body FROM resumes")]
    have = {(r["kind"], r["ref"]): r["content_hash"] for r in
            conn.execute("SELECT kind, ref, content_hash FROM embeddings WHERE model = %s", (model,))}
    done = 0
    for kind, ref, text in wanted:
        digest = _hash(text)
        if have.get((kind, ref)) == digest:
            continue
        conn.execute(
            """INSERT INTO embeddings (kind, ref, model, content_hash, embedding) VALUES (%s, %s, %s, %s, %s::vector)
               ON CONFLICT (kind, ref, model) DO UPDATE
               SET content_hash = EXCLUDED.content_hash, embedding = EXCLUDED.embedding, updated_at = now()""",
            (kind, ref, model, digest, _literal(embed_text(text, embed))))
        done += 1
    # Forget vectors whose application or resume is gone, or whose text was cleared.
    keep = {(k, r) for k, r, _ in wanted}
    for kind, ref in set(have) - keep:
        conn.execute("DELETE FROM embeddings WHERE kind = %s AND ref = %s AND model = %s", (kind, ref, model))
    return done


# ---------------------------------------------------------------- resumes

def list_resumes(conn: psycopg.Connection) -> list[dict]:
    return [{"name": r["name"], "text": r["body"], "updatedAt": r["updated_at"].isoformat()}
            for r in conn.execute("SELECT name, body, updated_at FROM resumes ORDER BY updated_at DESC")]


def save_resume(conn: psycopg.Connection, name: str, text: str) -> None:
    conn.execute("""INSERT INTO resumes (name, body) VALUES (%s, %s)
                    ON CONFLICT (name) DO UPDATE SET body = EXCLUDED.body, updated_at = now()""", (name.strip(), text))


def delete_resume(conn: psycopg.Connection, name: str) -> None:
    conn.execute("DELETE FROM resumes WHERE name = %s", (name,))


# ---------------------------------------------------------------- the match

def fit(conn: psycopg.Connection, settings: Settings, app_id: str, resume: str) -> dict:
    """Compare one application's posting with one resume. Raises MatchError when something is missing."""
    problem = ensure_schema(conn)
    if problem:
        raise MatchError(problem)
    app = conn.execute("SELECT posting FROM applications WHERE id = %s", (app_id,)).fetchone()
    if app is None:
        raise LookupError(app_id)
    cv = conn.execute("SELECT body FROM resumes WHERE name = %s", (resume,)).fetchone()
    if cv is None:
        raise MatchError(f"There is no saved resume named {resume!r}. Add its text under Resumes first.")
    if not app["posting"].strip():
        raise MatchError("This application has no posting text yet. Paste the posting into \"Posting text\" and save.")
    model, embed = embedder(settings)
    sync(conn, model, embed)

    args = {"model": model, "id": str(app_id), "resume": resume}
    # `<=>` is pgvector's cosine distance, so 1 - distance is cosine similarity.
    score = conn.execute(
        """SELECT 1 - (p.embedding <=> r.embedding) AS score
           FROM embeddings p, embeddings r
           WHERE p.kind = 'posting' AND p.ref = %(id)s AND p.model = %(model)s
             AND r.kind = 'resume' AND r.ref = %(resume)s AND r.model = %(model)s""", args).fetchone()["score"]
    rank = conn.execute(
        """SELECT count(*) AS postings,
                  count(*) FILTER (WHERE 1 - (p.embedding <=> r.embedding) > %(score)s) AS better
           FROM embeddings p, embeddings r
           WHERE p.kind = 'posting' AND p.model = %(model)s
             AND r.kind = 'resume' AND r.ref = %(resume)s AND r.model = %(model)s""", {**args, "score": score}).fetchone()
    similar = conn.execute(
        """SELECT a.id, a.company, a.role, a.stage, 1 - (e.embedding <=> me.embedding) AS score
           FROM embeddings me
           JOIN embeddings e ON e.kind = 'posting' AND e.model = me.model AND e.ref <> me.ref
           JOIN applications a ON a.id::text = e.ref
           WHERE me.kind = 'posting' AND me.ref = %(id)s AND me.model = %(model)s
           ORDER BY e.embedding <=> me.embedding
           LIMIT %(n)s""", {**args, "n": SIMILAR}).fetchall()

    asked = skills.find(app["posting"])
    has = set(skills.find(cv["body"]))
    return {
        "resume": resume, "model": model,
        "score": round(100 * score),                       # cosine similarity as a whole number out of 100
        "rank": rank["better"] + 1, "postings": rank["postings"],
        "missing": [s for s in asked if s not in has],     # in the order the posting mentions them
        "matched": [s for s in asked if s in has],
        "similar": [{"id": str(r["id"]), "company": r["company"], "role": r["role"], "stage": r["stage"],
                     "score": round(100 * r["score"])} for r in similar],
    }
