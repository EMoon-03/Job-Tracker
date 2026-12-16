"""Job-board watch: reading each board format, keyword matching, dedupe, taken-down postings, and the API."""

import datetime as dt
import io
import json
import urllib.error

import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import TEST_DB
from jobtracker import boards, cli
from test_api import make

DAY1, DAY2, DAY3 = dt.date(2026, 12, 1), dt.date(2026, 12, 2), dt.date(2026, 12, 3)

GREENHOUSE = {"jobs": [
    {"id": 4001, "title": "Software Engineer Intern (Summer 2027)", "absolute_url": "https://job-boards.greenhouse.io/harborline/jobs/4001",
     "location": {"name": "New York, NY"}, "content": "&lt;p&gt;Build &lt;strong&gt;data pipelines&lt;/strong&gt; in Python.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;SQL&lt;/li&gt;&lt;/ul&gt;"},
    {"id": 4002, "title": "Senior Account Executive", "absolute_url": "https://job-boards.greenhouse.io/harborline/jobs/4002",
     "location": {"name": "Remote"}, "content": ""}], "meta": {"total": 2}}
LEVER = [{"id": "a1b2", "text": "Machine Learning Engineer, New Grad", "hostedUrl": "https://jobs.lever.co/pinecrest/a1b2",
          "categories": {"commitment": "Full-time", "location": "Boston, MA", "team": "ML"}, "workplaceType": "hybrid",
          "descriptionPlain": "Train models.", "lists": [{"text": "You have", "content": "<li>PyTorch</li><li>Python</li>"}],
          "additionalPlain": "We are an equal opportunity employer."}]
ASHBY = {"jobs": [
    {"id": "u-1", "title": "Data Engineering Intern", "location": "San Francisco, CA", "employmentType": "Intern", "isListed": True,
     "isRemote": False, "workplaceType": "OnSite", "jobUrl": "https://jobs.ashbyhq.com/quillmark/u-1", "descriptionPlain": "Airflow and dbt."},
    {"id": "u-2", "title": "Hidden Role", "location": "", "isListed": False, "jobUrl": "", "descriptionPlain": ""}]}


class Board:
    """A stand-in for the network: `listing` is what the board shows right now."""
    def __init__(self, *postings):
        self.listing, self.calls = list(postings), 0

    def __call__(self, provider, token):
        self.calls += 1
        if isinstance(self.listing, Exception):
            raise self.listing
        return list(self.listing)


def job(n, title, text="Posting text."):
    return boards.Posting(str(n), title, "New York, NY", f"https://jobs.lever.co/acme/{n}", text, "Internship" if "Intern" in title else "")


@pytest.fixture()
def db_conn(client):
    with psycopg.connect(TEST_DB, row_factory=dict_row) as c:
        c.execute("TRUNCATE watched_boards CASCADE")
        c.commit()
        yield c


def test_each_board_format_is_read():
    gh = boards.parse("greenhouse", GREENHOUSE)
    assert [(p.external_id, p.title, p.location) for p in gh] == [
        ("4001", "Software Engineer Intern (Summer 2027)", "New York, NY"), ("4002", "Senior Account Executive", "Remote")]
    assert gh[0].text == "Build data pipelines in Python.\nSQL" and gh[0].job_type == "Internship"
    (lv,) = boards.parse("lever", LEVER)
    assert (lv.external_id, lv.title, lv.location, lv.job_type, lv.mode) == ("a1b2", "Machine Learning Engineer, New Grad", "Boston, MA", "Full-time", "Hybrid")
    assert lv.text.startswith("Train models.\n\nYou have\nPyTorch") and lv.text.endswith("equal opportunity employer.")
    (ash,) = boards.parse("ashby", ASHBY)                       # the unlisted role is left out
    assert (ash.title, ash.job_type, ash.mode, ash.text) == ("Data Engineering Intern", "Internship", "On-site", "Airflow and dbt.")
    with pytest.raises(boards.BoardError):
        boards.parse("workday", {})


def test_board_addresses_are_recognized():
    assert boards.parse_address("https://job-boards.greenhouse.io/harborline/jobs/4001") == ("greenhouse", "harborline")
    assert boards.parse_address("boards.greenhouse.io/harborline") == ("greenhouse", "harborline")
    assert boards.parse_address("https://jobs.lever.co/pinecrest/a1b2?utm=x") == ("lever", "pinecrest")
    assert boards.parse_address("https://jobs.ashbyhq.com/quillmark") == ("ashby", "quillmark")
    with pytest.raises(boards.BoardError, match="isn't a Greenhouse, Lever or Ashby"):
        boards.parse_address("https://harborline.example/careers")


def test_keywords_match_whole_words_only():
    words = boards.keywords(" Intern, new grad ,, ML ")
    assert words == ["intern", "new grad", "ml"]
    assert boards.title_matches("Software Engineer Intern (Summer 2027)", words)
    assert boards.title_matches("ML Engineer", words) and boards.title_matches("SWE, New Grad", words)
    assert not boards.title_matches("Internal Tools Engineer", words) and not boards.title_matches("HTML Developer", words)
    assert boards.title_matches("Anything at all", [])


def test_fetch_turns_network_problems_into_messages(monkeypatch):
    def respond(body=None, error=None):
        def opener(req, timeout):
            assert req.full_url == "https://api.lever.co/v0/postings/pinecrest?mode=json"
            if error:
                raise error
            return io.BytesIO(body)
        monkeypatch.setattr(boards.urllib.request, "urlopen", opener)
    respond(json.dumps(LEVER).encode())
    assert boards.fetch("lever", "pinecrest")[0].title == "Machine Learning Engineer, New Grad"
    respond(error=urllib.error.HTTPError("u", 404, "Not Found", {}, None))
    with pytest.raises(boards.BoardError, match="Lever has no board named 'pinecrest'"):
        boards.fetch("lever", "pinecrest")
    respond(error=urllib.error.URLError("timed out"))
    with pytest.raises(boards.BoardError, match="Couldn't reach Lever: timed out"):
        boards.fetch("lever", "pinecrest")
    respond(b"<html>maintenance</html>")
    with pytest.raises(boards.BoardError, match="sent something unexpected"):
        boards.fetch("lever", "pinecrest")
    with pytest.raises(boards.BoardError, match="isn't valid"):
        boards.fetch("lever", "../../etc/passwd")                # never reaches the network


def test_matching_postings_join_the_wishlist_once(client, db_conn):
    board_id = boards.add_board(db_conn, "lever", "acme", "", "intern")
    net = Board(job(1, "Data Science Intern", "Python and SQL."), job(2, "Staff Engineer"))
    r = boards.poll(db_conn, today=DAY1, fetcher=net)["boards"][0]
    assert (r["open"], r["matching"], r["added"], r["closed"], r["error"]) == (2, 1, ["Data Science Intern"], [], "")
    db_conn.commit()
    (app,) = client.get("/api/applications").json()
    assert (app["company"], app["role"], app["stage"], app["source"], app["type"]) == ("Acme", "Data Science Intern", "wishlist", "Lever board", "Internship")
    assert app["url"] == "https://jobs.lever.co/acme/1" and app["posting"] == "Python and SQL." and app["postingClosed"] == ""
    assert boards.poll(db_conn, today=DAY2, fetcher=net)["boards"][0]["added"] == []      # nothing new the second time
    db_conn.commit()
    assert len(client.get("/api/applications").json()) == 1
    (b,) = boards.list_boards(db_conn)
    assert (b["id"], b["open"], b["matching"], b["added"], b["error"]) == (board_id, 2, 1, 1, "") and b["polledAt"]


def test_a_role_you_already_track_is_linked_not_duplicated(client, db_conn):
    mine, _ = make(client, company="Acme Inc.", role="Data Science Intern")
    boards.add_board(db_conn, "lever", "acme", "Acme", "intern")
    r = boards.poll(db_conn, today=DAY1, fetcher=Board(job(1, "Data Science Intern")))["boards"][0]
    db_conn.commit()
    assert r["added"] == [] and len(client.get("/api/applications").json()) == 1
    assert str(db_conn.execute("SELECT application_id FROM board_postings").fetchone()["application_id"]) == mine


def test_a_posting_that_disappears_is_flagged_and_unflagged_if_it_returns(client, db_conn):
    boards.add_board(db_conn, "lever", "acme", "", "intern")
    net = Board(job(1, "Data Science Intern"), job(2, "Design Intern"))
    boards.poll(db_conn, today=DAY1, fetcher=net); db_conn.commit()
    net.listing = [job(2, "Design Intern")]
    r = boards.poll(db_conn, today=DAY2, fetcher=net)["boards"][0]; db_conn.commit()
    assert r["closed"] == ["Data Science Intern"]
    apps = {a["role"]: a for a in client.get("/api/applications").json()}
    assert apps["Data Science Intern"]["postingClosed"] == "2026-12-02" and apps["Design Intern"]["postingClosed"] == ""
    assert apps["Data Science Intern"]["events"][-1]["text"] == "Posting was taken down from the job board"
    assert boards.poll(db_conn, today=DAY3, fetcher=net)["boards"][0]["closed"] == []      # only reported once
    net.listing = [job(1, "Data Science Intern"), job(2, "Design Intern")]
    boards.poll(db_conn, today=DAY3, fetcher=net); db_conn.commit()
    assert {a["postingClosed"] for a in client.get("/api/applications").json()} == {""}


def test_a_loose_keyword_cannot_flood_the_wishlist_and_one_bad_board_does_not_stop_the_rest(client, db_conn, monkeypatch):
    monkeypatch.setattr(boards, "MAX_NEW_PER_BOARD", 2)
    boards.add_board(db_conn, "lever", "acme", "", "")
    boards.add_board(db_conn, "ashby", "broken", "", "")
    listing = [job(n, f"Role number {n * 111}") for n in range(1, 6)]

    def net(provider, token):
        if token == "broken":
            raise boards.BoardError("Ashby has no board named 'broken'.")
        return listing
    first = {b["company"]: b for b in boards.poll(db_conn, today=DAY1, fetcher=net)["boards"]}
    db_conn.commit()
    assert len(first["Acme"]["added"]) == 2 and first["Acme"]["held"] == 3 and first["Broken"]["error"].startswith("Ashby has no board")
    assert len(boards.poll(db_conn, today=DAY2, fetcher=net)["boards"][0]["added"]) == 2  # the rest follow on later checks
    db_conn.commit()
    assert {b["company"]: b["error"] for b in boards.list_boards(db_conn)} == {"Acme": "", "Broken": "Ashby has no board named 'broken'."}


def test_api_adds_checks_and_removes_a_board(client, db_conn, monkeypatch):
    net = Board(job(1, "Data Science Intern"))
    monkeypatch.setattr(boards, "fetch", net)
    r = client.post("/api/boards", json={"url": "https://jobs.lever.co/acme", "keywords": "intern"})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["added"] == ["Data Science Intern"] and r.json()["boards"][0]["company"] == "Acme"
    net.listing = []
    polled = client.post("/api/boards/poll").json()
    assert polled["results"][0]["closed"] == ["Data Science Intern"] and polled["boards"][0]["open"] == 0
    assert client.post("/api/boards", json={"url": "https://example.com/jobs"}).status_code == 422
    net.listing = boards.BoardError("Lever has no board named 'nope'.")
    assert "no board named" in client.post("/api/boards", json={"provider": "lever", "token": "nope"}).json()["detail"]
    board_id = client.get("/api/boards").json()[0]["id"]
    assert client.delete(f"/api/boards/{board_id}").status_code == 204 and client.get("/api/boards").json() == []
    assert len(client.get("/api/applications").json()) == 1            # removing a board keeps what it added


def test_cli_reports_each_board(client, db_conn, monkeypatch, capsys):
    cli.main(["watch-poll"])
    assert "No job boards are watched yet" in capsys.readouterr().out
    boards.add_board(db_conn, "lever", "acme", "", "intern"); db_conn.commit()
    monkeypatch.setattr(boards, "fetch", Board(job(1, "Data Science Intern"), job(2, "Staff Engineer")))
    cli.main(["watch-poll"])
    assert "Acme: 2 open, 1 match your keywords, 1 added to the wishlist, 0 taken down" in capsys.readouterr().out
