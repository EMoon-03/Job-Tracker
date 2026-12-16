"""Resume match: skills spotting, the pgvector queries (with a stand-in embedding model), and the API."""

import hashlib
import math
import re
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import TEST_DB
from jobtracker import match, skills
from jobtracker.config import get_settings

ML = ("Machine Learning Intern. Train models in Python with PyTorch, evaluate LLM systems, "
      "and ship them on AWS with Docker and Kubernetes. Experience with SQL and Spark is a plus.")
ML2 = "Applied Scientist Intern: deep learning research in Python and PyTorch, LLM evaluation, experiments on AWS."
WEB = "Frontend Engineer. Build interfaces using TypeScript, React and CSS; write Playwright checks."
RESUME = "MS student. Built a Python CLI on LLM APIs, trained models in PyTorch, deployed with Docker. Knows SQL and Git."


def fake_embed(texts):
    """A stand-in model: each longer word lands in one of 512 slots, so texts that share words point the same way."""
    out = []
    for t in texts:
        v = [0.0] * 512
        for w in re.findall(r"[a-z+#]{4,}", t.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 512] += 1.0
        out.append(v)
    return out


@pytest.fixture()
def vectors(client, monkeypatch):
    """The API client, with pgvector ready and the stand-in model plugged in. Skips where pgvector is missing."""
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        problem = match.ensure_schema(c)
    if problem:
        pytest.skip("this PostgreSQL has no pgvector extension")
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute("TRUNCATE resumes, embeddings")
    monkeypatch.setattr(match, "embedder", lambda settings: ("fake:512", fake_embed))
    return client


def add(client, company, role, posting):
    app_id = str(uuid.uuid4())
    r = client.put(f"/api/applications/{app_id}", json={"company": company, "role": role, "posting": posting, "events": []})
    assert r.status_code == 200, r.text
    return app_id


def test_skills_are_found_in_order_and_ordinary_words_are_not_skills():
    text = ("We use Python, Go, and C++ on AWS (Kubernetes). Experience with React/Node.js, PostgreSQL, CI/CD and "
            "machine-learning. Knowledge of R, SQL and RESTful APIs; Spring Boot; k8s.")
    assert skills.find(text) == ["Python", "Go", "C++", "AWS", "Kubernetes", "React", "Node.js", "PostgreSQL",
                                 "CI/CD", "machine learning", "R", "SQL", "REST", "Spring"]
    assert skills.find("Go beyond in R&D. The C-suite will react quickly and enjoy the rest. Spring 2027 Internship. "
                       "A swift spark of rust; we excel together. TS/SCI eligible. JavaScripty.") == []


def test_long_text_is_split_averaged_and_scaled_to_length_one():
    text = " ".join(f"word{i}" for i in range(500))
    assert len(match.chunks(text)) == 3 and len(match.chunks("word " * 100_000)) == match.MAX_CHUNKS
    v = match.embed_text(text, fake_embed)
    assert len(v) == 512 and math.isclose(sum(x * x for x in v), 1.0, rel_tol=1e-9)


def test_posting_text_is_saved_with_the_application(client):
    app_id = add(client, "Harborline", "ML Intern", ML)
    assert client.get(f"/api/applications/{app_id}").json()["posting"] == ML


def test_fit_scores_ranks_lists_missing_skills_and_finds_similar_roles(vectors):
    ml, ml2, web = add(vectors, "Harborline", "ML Intern", ML), add(vectors, "Pinecrest", "Applied Scientist", ML2), \
        add(vectors, "Quillmark", "Frontend Engineer", WEB)
    add(vectors, "No Posting Co", "Engineer", "")
    assert vectors.put("/api/resumes", json={"name": "Resume – ML v3", "text": RESUME}).status_code == 200

    r = vectors.get(f"/api/applications/{ml}/match", params={"resume": "Resume – ML v3"})
    assert r.status_code == 200, r.text
    fit = r.json()
    assert fit["model"] == "fake:512" and 0 < fit["score"] <= 100 and fit["postings"] == 3
    assert fit["matched"] == ["Python", "PyTorch", "LLM", "Docker", "SQL"]
    assert fit["missing"] == ["machine learning", "AWS", "Kubernetes", "Spark"]
    assert [s["company"] for s in fit["similar"]] == ["Pinecrest", "Quillmark"]       # the other ML role comes first
    assert fit["similar"][0]["score"] > fit["similar"][1]["score"] and fit["similar"][0]["id"] == ml2

    far = vectors.get(f"/api/applications/{web}/match", params={"resume": "Resume – ML v3"}).json()
    assert far["score"] < fit["score"] and far["rank"] == 3 and fit["rank"] in (1, 2)


def test_vectors_are_reused_until_the_text_changes_and_removed_with_it(vectors, monkeypatch):
    calls = []
    monkeypatch.setattr(match, "embedder", lambda s: ("fake:512", lambda texts: calls.append(len(texts)) or fake_embed(texts)))
    ml = add(vectors, "Harborline", "ML Intern", ML)
    vectors.put("/api/resumes", json={"name": "cv", "text": RESUME})
    url, q = f"/api/applications/{ml}/match", {"resume": "cv"}
    assert vectors.get(url, params=q).status_code == 200 and len(calls) == 2          # the posting and the resume
    assert vectors.get(url, params=q).status_code == 200 and len(calls) == 2          # nothing changed: no model call
    vectors.put("/api/resumes", json={"name": "cv", "text": RESUME + " Also Kubernetes."})
    again = vectors.get(url, params=q).json()
    assert len(calls) == 3 and "Kubernetes" in again["matched"]
    with psycopg.connect(TEST_DB, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM embeddings").fetchone()["n"] == 2
        vectors.delete(f"/api/applications/{ml}")
        other = add(vectors, "Pinecrest", "Applied Scientist", ML2)
        vectors.get(f"/api/applications/{other}/match", params=q)
        refs = {r["ref"] for r in c.execute("SELECT ref FROM embeddings")}
    assert refs == {other, "cv"}


def test_fit_says_what_is_missing(vectors):
    empty, ml = add(vectors, "No Posting Co", "Engineer", ""), add(vectors, "Harborline", "ML Intern", ML)
    r = vectors.get(f"/api/applications/{ml}/match", params={"resume": "nope"})
    assert r.status_code == 409 and "no saved resume named 'nope'" in r.json()["detail"]
    vectors.put("/api/resumes", json={"name": "cv", "text": RESUME})
    r = vectors.get(f"/api/applications/{empty}/match", params={"resume": "cv"})
    assert r.status_code == 409 and "no posting text" in r.json()["detail"]
    assert vectors.get(f"/api/applications/{uuid.uuid4()}/match", params={"resume": "cv"}).status_code == 404
    assert vectors.delete("/api/resumes", params={"name": "cv"}).status_code == 204
    assert vectors.get("/api/resumes").json() == []


def test_status_and_model_choice(vectors, monkeypatch):
    monkeypatch.undo()                                     # use the real embedder() for this test
    import dataclasses
    s = dataclasses.replace(get_settings(), embed_provider="", embed_model="", openai_api_key=None)
    monkeypatch.setattr(match, "_installed", lambda module: False)
    with pytest.raises(match.MatchError, match="No embedding model is set up"):
        match.embedder(s)
    with pytest.raises(match.MatchError, match="local embedding model isn't installed"):
        match.embedder(dataclasses.replace(s, embed_provider="local"))
    with pytest.raises(match.MatchError, match="use local or openai"):
        match.embedder(dataclasses.replace(s, embed_provider="cohere"))
    monkeypatch.setattr(match, "_installed", lambda module: True)
    assert match.embedder(s)[0] == "local:" + match.LOCAL_MODEL
    assert match.embedder(dataclasses.replace(s, embed_provider="openai", openai_api_key="k"))[0] == "openai:" + match.OPENAI_MODEL
    assert match.embedder(dataclasses.replace(s, embed_provider="openai", openai_api_key="k", embed_model="x"))[0] == "openai:x"
    with pytest.raises(match.MatchError, match="need OPENAI_API_KEY"):
        match.embedder(dataclasses.replace(s, embed_provider="openai"))
    with psycopg.connect(TEST_DB, row_factory=dict_row) as c:
        ok = match.status(c, dataclasses.replace(s, embed_provider="openai", openai_api_key="k"))
        assert ok == {"available": True, "reason": "", "model": "openai:" + match.OPENAI_MODEL}
        off = match.status(c, dataclasses.replace(s, embed_provider="openai"))
        assert off["available"] is False and "OPENAI_API_KEY" in off["reason"]
