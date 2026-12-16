# Job Tracker

[![CI](https://github.com/EMoon-03/job-tracker/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/EMoon-03/job-tracker/actions/workflows/ci.yml)

A job application tracker that replaced my Excel sheet. A FastAPI backend stores everything in PostgreSQL, a keyboard-first kanban UI sits on top, and an optional Gmail sync picks up confirmations, assessment invites, interview requests and rejections from my inbox.

**[Live demo](https://job-tracker-demo.onrender.com)** runs on sample data from invented companies and resets every hour. It's on a free server, so the first visit can take up to a minute to wake it.

![Overview: scoreboard, stage spectrum, Gmail suggestions and the needs-attention queue](docs/screenshots/overview.png)

**Stack:** Python 3.11+, FastAPI, PostgreSQL (psycopg 3, plain SQL migrations), vanilla JS/HTML/CSS, IMAP for Gmail, optional Claude or OpenAI API. Tests run with pytest against a real Postgres database, on every push, in GitHub Actions. There's a Docker Compose setup too.

## Features

- **Board.** Applications move through Wishlist → Applied → Assessment → Interviewing → Offer → Closed (rejected / withdrawn / ghosted). Drag a card to change its stage, and the move is logged on its timeline with the date.
- **Needs attention.** Shows overdue follow-ups, wishlist deadlines in the next 7 days, and applications that have gone quiet: 21 days with no reply after applying, or 10 days with no update after an assessment or interview.
- **List and Stats.** The list can be sorted and searched. Stats covers reply and interview rates, applications sent per week, and breakdowns by sector, source and job type. It also shows how long each stage usually lasts and what tends to come next, and compares reply rates between resume versions. A Sankey diagram shows where every sent application went: how many reached each stage and how many ended in an offer, a rejection, or no reply. It refreshes itself every 30 seconds while the Stats page is open, is computed fresh from the database each time, and nothing about it is stored.
- **Next steps.** Each application can have a "next step" and a date (say, *CodeSignal OA, Thu*), shown on its card and flagged once it's due.
- **Keyboard-first.** Press `?` in the app for the full list of shortcuts.
- **Light and dark.** Follows your system setting. The sun/moon button (or `T`) switches it, and switching back to your system's theme makes the app follow the system again.
- **Browser extension.** A toolbar button that saves the posting you're looking at to the wishlist, with its text. See [extension/README.md](extension/README.md).
- **Calendar files.** **Calendar ↓** on an application downloads its next step (an interview, an assessment due date) or apply-by date as an `.ics` event; **Export → Calendar file** gets all of them. Events are all-day, and importing a newer file updates them in place.
- **Excel in and out.** Import an `.xlsx`/`.csv` file, or paste cells copied from Excel. Export to `.xlsx` or CSV.
- **Fill from a job posting (optional).** Paste a posting and Claude or ChatGPT fills in the company, role, location, pay and deadline. See [AI help](#ai-help-optional).
- **Watchlist.** Follow companies' Greenhouse, Lever and Ashby job boards: new roles matching your keywords land on the wishlist, and a role is flagged when its posting is taken down. See [Watchlist](#watchlist).
- **Resume fit (optional).** Compare a posting with one of your resumes: a similarity score, the skills the posting asks for that the resume lacks, and the most similar roles you already track. Vectors are stored and searched in PostgreSQL with pgvector. See [Resume fit](#resume-fit-optional).
- **Gmail sync.** Finds application confirmations, assessment invites, interview requests and rejections in your inbox. New applications are added automatically, and stage changes wait for you to accept them.
- **Plain SQL underneath.** Two tables and a reporting view. Query them from `psql` (see `sql/queries.sql`).

## Screenshots

| Board | Stats |
| --- | --- |
| ![Kanban board with cards in each stage](docs/screenshots/board.png) | ![Stats: conversion funnel, time to hear back, sent per week, activity heatmap](docs/screenshots/stats.png) |

| Dark mode | Board, dark |
| --- | --- |
| ![Overview in dark mode](docs/screenshots/overview-dark.png) | ![Kanban board in dark mode](docs/screenshots/board-dark.png) |

![Detail panel in dark mode, with stage stepper, next step and fields](docs/screenshots/detail-dark.png)

## Setup

The app runs on Linux and Windows. Pick your system below; after setup, everything works the same way on both. If you'd rather not install Python and PostgreSQL, use [Docker](#docker-any-system) instead.

### Linux

**1. PostgreSQL.** Skip any step if you've already done them.

```fish
sudo pacman -S --needed postgresql uv
sudo -iu postgres initdb -D /var/lib/postgres/data      # first time only
sudo systemctl enable --now postgresql
sudo -iu postgres createuser -s $USER                   # a Postgres role matching your Linux user
```

The default connection string is `postgresql:///jobtracker`. It connects over the local Unix socket as your Linux user, with no password. The app creates the `jobtracker` database the first time it runs.

**2. The app.**

```fish
cd job-tracker
cp .env.example .env         # optional: Gmail app password, Claude key
uv tool install .            # puts `jobtracker` in ~/.local/bin
uv tool update-shell         # first time only, if fish can't find `jobtracker`
jobtracker install           # runs it in the background now and on every login
```

Open http://localhost:8765, or search "Job Tracker" in your app launcher. There's no terminal to keep open. `jobtracker install` does four things:
- copies `.env` to `~/.config/jobtracker/env`, where the app reads its settings from now on;
- creates the database;
- adds a systemd user service;
- adds a launcher entry.

If the app doesn't come up, `journalctl --user -u jobtracker -e` shows why.

### Windows 10 / 11

Run these in PowerShell or Windows Terminal. None of them need an admin window, but the PostgreSQL installer will ask for approval once.

**1. PostgreSQL and uv.**

```powershell
winget install --id PostgreSQL.PostgreSQL.18 -e
winget install --id astral-sh.uv -e
```

Installed this way, PostgreSQL runs as a Windows service that starts with the computer. Its superuser is `postgres`, with the password `postgres`. If you installed it some other way and picked your own password, use that password below. Close and reopen the terminal so `uv` is on your PATH.

**2. The app.** Unzip or clone the project, then:

```powershell
cd job-tracker
copy .env.example .env
notepad .env
```

In Notepad, add this line, then save:

```
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/jobtracker
```

Windows has no Unix socket, so the app needs the address and password spelled out. If your password has symbols such as `@`, `:` or `/`, [URL-encode](https://developer.mozilla.org/en-US/docs/Glossary/Percent-encoding) them. Then run:

```powershell
uv tool install .
uv tool update-shell         # first time only; then open a new terminal
jobtracker install
```

Open http://localhost:8765, or type "Job Tracker" in the Start menu. `jobtracker install` does four things:
- copies `.env` to `%APPDATA%\jobtracker\env`, where the app reads its settings from now on;
- creates the database;
- adds the app to your sign-in programs, so it starts whenever you sign in to Windows;
- adds a Start-menu shortcut.

It runs without a window. If it doesn't come up, its log is at `%LOCALAPPDATA%\jobtracker\jobtracker.log`. To see it in Task Manager or under **Settings → Apps → Startup**, look for `jobtracker-bg`.

### Docker (any system)

With [Docker](https://docs.docker.com/get-started/get-docker/) installed (Compose 2.24 or newer), one command builds the app and starts it next to its own PostgreSQL 18:

```sh
docker compose up --build -d
```

Open http://localhost:8765. The first build takes a few minutes; later starts take seconds. Both containers come back by themselves after a reboot, as long as Docker itself starts.

| To... | Run |
|---|---|
| Stop it (data is kept) | `docker compose down` |
| Update to a new version | `git pull`, then `docker compose up --build -d` |
| See the app's log | `docker compose logs -f app` |
| Sync Gmail from a terminal | `docker compose exec app jobtracker sync-gmail` |
| Back up the database | `docker compose exec -T db pg_dump -U jobtracker --no-owner jobtracker > backup.sql` |
| Delete everything, data included | `docker compose down --volumes` |

Things that differ from a normal install:

- **It has its own database.** Your applications live in a Docker volume named `job-tracker_pgdata`, separate from any PostgreSQL installed on your computer. See below for copying a local tracker into it.
- **Settings** come from an optional `.env` file in the project folder: the same Gmail, AI and `JOBTRACKER_PASSWORD` lines described below. `DATABASE_URL`, `JOBTRACKER_HOST` and `JOBTRACKER_PORT` in that file are ignored. After editing it, run `docker compose up -d --force-recreate app`.
- **Port already taken?** A tracker installed the normal way already uses 8765. Pick another port for the Docker one: `JOBTRACKER_DOCKER_PORT=8766 docker compose up -d`.
- **Only this computer can open it.** The port is published on `127.0.0.1`, and the database isn't published at all.
- `jobtracker install`, `restart`, `uninstall` and `backup` are for the normal install. Use the commands in the table above.

To copy a tracker from a normal install into the Docker one (this replaces whatever the Docker tracker holds):

```sh
jobtracker backup -o tracker.sql          # the normal install's data
docker compose stop app
docker compose exec -T db dropdb -U jobtracker --force jobtracker
docker compose exec -T db createdb -U jobtracker jobtracker
docker compose exec -T db psql -U jobtracker -q jobtracker < tracker.sql
docker compose start app
```

The database is emptied first because the app creates its tables on first start, and a backup can't be loaded on top of them. Your local PostgreSQL must not be newer than the one in Docker (18).

### Day to day (both systems)

| To... | Run |
| --- | --- |
| Apply settings changes | `jobtracker restart` |
| Update to a new version | from the project folder: `uv tool install . --reinstall` then `jobtracker restart` |
| Import your data | `jobtracker import-json file.json` (works while the app is running) |
| Remove the background app | `jobtracker uninstall` (keeps your settings and data) |

**Just trying it out?** Run `uv run jobtracker serve --open` from the project folder instead. It stops when you close the terminal.

### Bring your data over

- **From your Excel sheet:** click **Import from Excel**, choose the file, check how the columns were matched, then import.
- **From the claude.ai tracker:** click **Export → Excel** there, then import that file here.

The import skips any row whose company and role (ignoring case) match an application you already have.

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| `N` | New application |
| `/` | Search |
| `1` `2` `3` | Board / List / Stats |
| `↑↓←→` or `h j k l` | Move between cards |
| `Enter` | Open details |
| `]` / `[` | Move the selected card to the next / previous stage |
| `X` | Close out as rejected, withdrawn or ghosted (then `R` / `W` / `G`) |
| `F` | Remind me in 3 days |
| `T` | Switch light / dark mode |
| `Ctrl+S` | Save (in the details panel) |
| `Esc` | Close the panel or dialog |

## Gmail sync

The app reads your mail over IMAP using a Google **app password**. Mail is opened read-only and nothing gets marked as read.

1. Turn on 2-Step Verification for your Google account, if it isn't on already.
2. Create an app password at **myaccount.google.com/apppasswords**. Name it something like "Job Tracker" and copy the 16 characters.
3. Add both to your settings file. That's `~/.config/jobtracker/env` on Linux and `%APPDATA%\jobtracker\env` on Windows once you've run `jobtracker install`, or `.env` in the project folder before that:
   ```
   GMAIL_ADDRESS=you@gmail.com
   GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
   ```
4. Run `jobtracker restart`. A **Sync Gmail** button appears (shortcut `G`). You can also run `jobtracker sync-gmail` from a terminal.

What a sync does:

| Email | Result |
| --- | --- |
| Application confirmation for something you don't track yet | New card in **Applied**, dated the day of the email |
| Assessment invite, interview request, rejection or offer for something you track | A suggestion in the **From Gmail** panel: Accept, Dismiss, or open the email |
| "Application viewed" (LinkedIn) or "assessment completed" | A note on that application's timeline |
| Harper (matchharper.com) job digest | One **Wishlist** card per recommended role, with source "Harper", the employer or Harper link, and Harper's summary in the notes. Skips roles you already track |
| Anything else (newsletters, job alerts, your own sent mail) | Ignored |

Each email is processed once; the app keeps a record of what it has already handled. The first sync looks back 30 days, unless you set `GMAIL_SYNC_SINCE=2026-08-01` or run `jobtracker sync-gmail --since 2026-08-01`. Later syncs pick up from the last one. With [AI help](#ai-help-optional) turned on, Claude or ChatGPT names the company when the built-in rules can't tell, as with emails from job boards or applicant-tracking systems.

To turn it off, remove the two lines from the settings file and run `jobtracker restart`. To revoke access completely, delete the app password in your Google account.

### How accurate is the sorting?

`jobtracker eval-email` scores the sync's rules against emails you have labeled by hand, and reports precision and recall for each kind of email. `jobtracker eval-email-fetch` builds that test set from your own inbox; it never leaves your machine. See [evals/README.md](evals/README.md).

## AI help (optional)

Two features use an AI model. Everything else works without one.

- **Fill from posting:** fills in a new application from a job posting you paste in.
- **Gmail fallback:** names the company in emails that the built-in rules can't place.

You can use **Claude** or **ChatGPT**. Both need an API key, which is billed per use, separately from a claude.ai or ChatGPT subscription.

| | Claude | ChatGPT |
| --- | --- | --- |
| Get a key | console.anthropic.com | platform.openai.com |
| Install (from the project folder) | `uv tool install '.[claude]' --reinstall` | `uv tool install '.[openai]' --reinstall` |
| Setting | `ANTHROPIC_API_KEY=...` | `OPENAI_API_KEY=...` |
| Default model (change with) | `claude-haiku-5-5` (`JOBTRACKER_CLAUDE_MODEL`) | `gpt-6-luna` (`JOBTRACKER_OPENAI_MODEL`) |

Add the key to your settings file and run `jobtracker restart`. A **Fill from posting** button then appears in the top bar. To keep both installed, use `'.[claude,openai]'`. With both keys set, Claude is used; add `JOBTRACKER_AI=openai` to use ChatGPT instead. To turn it off, comment out the key and restart.

### How accurate is it?

`jobtracker eval-extract` scores "Fill from posting" field by field against postings you labeled by hand, and compares Claude with ChatGPT on the same set. It reports accuracy with a confidence interval, how often the model invents a value the posting doesn't state, and every miss. See [evals/README.md](evals/README.md).

## Watchlist

**Watchlist** in the top bar follows companies' public job boards, so new roles reach your wishlist without you checking each site.

1. Paste the address of a company's job list. Three systems are supported, because they publish their boards as open data: **Greenhouse** (`job-boards.greenhouse.io/acme`), **Lever** (`jobs.lever.co/acme`) and **Ashby** (`jobs.ashbyhq.com/acme`). Open any posting on the company's careers page and look at the address to see which one it uses.
2. Give keywords such as `intern, new grad, machine learning`. A role is added only if its title contains one of them as whole words (`intern` doesn't match "Internal Tools"). Leave it blank to take every role.
3. Matching roles appear on the wishlist with their location, link and full posting text, which makes them ready for [Resume fit](#resume-fit-optional).

After that:

- The running tracker re-checks each board every 6 hours (`JOBTRACKER_WATCH_HOURS`; `0` turns that off). **Check all now** and `jobtracker watch-poll` do it on demand.
- A role you already track (same link, or same company and nearly the same title) is linked, not added twice.
- When a posting disappears from the board, its card says **Posting closed** and, if it is still on your wishlist, it shows up under Needs attention. If the posting comes back, the flag clears.
- At most 25 roles per company are added in one check; the rest follow on the next ones. That keeps a loose keyword from burying your board.
- **Stop watching** removes the company from the list and keeps the roles it added.

Companies on other systems (Workday, iCIMS, their own sites) can't be watched: those don't offer an open list.

## Resume fit (optional)

Open an application, paste the job description into **Posting text**, save, and press **Check fit**. You get:

- **A similarity score** between that posting and one of your resumes, and where it ranks among your other postings.
- **Skills the posting asks for that the resume doesn't mention**, and the ones they share.
- **The most similar roles you already track**, so you can reuse what worked.

"Fill from posting" keeps the text you pasted, so postings added that way are ready to compare. Resumes are saved as text under **Resumes…**; name each one the way you write it in "Resume version" and it is picked automatically.

It needs two things, and the tracker runs as before without them:

1. **pgvector**, a PostgreSQL extension that stores the vectors and finds the nearest ones. Arch/CachyOS: `sudo pacman -S pgvector`. Debian/Ubuntu: `sudo apt install postgresql-18-pgvector` (match your PostgreSQL version). Windows: build it once, following the [pgvector README](https://github.com/pgvector/pgvector#windows). Docker: already included. The app enables it on first use; if your database user isn't allowed to, the Resume fit section shows the one command to run.
2. **An embedding model**, either one:

   | | Local (default) | OpenAI |
   |---|---|---|
   | Install | `uv tool install '.[match]' --force` | `uv tool install '.[openai]' --force` |
   | Setting | none | `OPENAI_API_KEY=...` |
   | Model | `BAAI/bge-small-en-v1.5`, about 70 MB, downloaded on first use | `text-embedding-3-small` |
   | Your text | stays on your computer | is sent to OpenAI |

   `uv tool install` replaces what was installed before, so name every extra you use in one command. If you already use Claude for "Fill from posting", that is `uv tool install '.[claude,match]' --force`.

   With both installed, the local one is used; add `JOBTRACKER_EMBED=openai` to switch. Vectors from different models are kept apart, so switching just means the next check recomputes them.

What the numbers mean:

- The score is the cosine similarity of the two texts' vectors, out of 100. It says how alike the wording and topics are. It is not a prediction of getting an interview, and scores from the two models are not comparable with each other.
- Skills come from a fixed list of software and data terms in [skills.py](src/jobtracker/skills.py), matched by spelling. A resume that says "container orchestration" will still be told it is missing "Kubernetes".
- Postings without text are left out of the ranking and the similar roles.

## Live demo (Render + Neon, free)

The public demo runs with `JOBTRACKER_DEMO=1`:

- It loads sample data from invented companies on startup and resets it every hour.
- Gmail sync is simulated (two sample suggestions), and "Fill from a posting" is off, so no email or API keys are involved.
- Visitors can try everything, within limits: at most 150 applications and small request bodies.

Your own applications never go near it.

1. **Database (Neon).** Sign up at neon.com, create a project, and copy the connection string. Turn **Connection pooling** off first so you get the direct connection; the app runs its own pool and uses advisory locks. It looks like `postgresql://…@ep-….neon.tech/neondb?sslmode=require`.
2. **Web service (Render).** Sign up at render.com with GitHub, then choose **New → Blueprint** and pick the `job-tracker` repo. Render reads `render.yaml`, creates a free web service, and asks for `DATABASE_URL`: paste the Neon string.
3. Wait for the first deploy, then open `https://job-tracker-demo.onrender.com` (or whatever name Render gave it) and update the link at the top of this README.

Every push to `main` redeploys. Free Render services sleep after 15 minutes without traffic and take about a minute to wake. Neon's free database doesn't expire. Render's free Postgres does, which is why it isn't used here.

## You can host your own tracker (private)

For your real data, the simplest option is to keep running it locally. If you want it reachable from your phone too, deploy a second Render service the same way, but:

- leave `JOBTRACKER_DEMO` unset;
- give it its own Neon database;
- set `JOBTRACKER_PASSWORD` to a long random password.

The app then asks for that password, through the browser's sign-in prompt over HTTPS. Any username works. To move your data across, use `uv run jobtracker backup` locally, then `psql "<neon url>" < jobtracker-YYYY-MM-DD.sql`. Gmail sync works there too if you add `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`.

## Commands

After `uv tool install .` the command is just `jobtracker`. From a checkout without installing it, prefix each command with `uv run`.

| Command | What each command line does |
| --- | --- |
| `jobtracker install` / `uninstall` | Run in the background, start on login, add a launcher entry; or undo that |
| `jobtracker restart` | Restart the background app after editing settings or updating |
| `jobtracker serve [--open] [--port 8765]` | Run the app in this terminal (`--reload` for development) |
| `jobtracker migrate` | Create or upgrade the tables |
| `jobtracker backup [-o file.sql]` | `pg_dump` the database to a dated `.sql` file (on Windows it finds `pg_dump` in the PostgreSQL install folder) |
| `jobtracker sync-gmail [--since YYYY-MM-DD]` | Pull new application emails from Gmail (see above) |
| `jobtracker eval-labels folder` | Create a blank label file for each posting in a test set (see [evals/README.md](evals/README.md)) |
| `jobtracker eval-extract folder [--ai claude] [--limit N]` | Score "Fill from posting" against the labeled postings and write a report |
| `jobtracker import-json file.json` | Import applications, timelines included, from a JSON file. Works while the app is running. Skips company + role pairs you already have |

To restore a backup into a fresh database: `createdb jobtracker && psql jobtracker < jobtracker-2026-11-17.sql`.

If the app doesn't come up after `jobtracker install`, check its log: `journalctl --user -u jobtracker -e` on Linux, `%LOCALAPPDATA%\jobtracker\jobtracker.log` on Windows.

## Schema

```
applications            one row per application (company, role, stage, dates, source, contact, notes, ...)
application_events      timeline: stage changes and notes, FK → applications ON DELETE CASCADE
application_overview    view: applications + last_activity, sent, heard_back, interviewed, days_to_response
application_stage_spans view: one row per visit to a stage (entered_on, left_on, days, next_stage)
resumes                 the text of each resume version, for Resume fit
embeddings              vectors for postings and resumes (created on first use; needs pgvector)
watched_boards          companies whose job boards are followed, with their keywords
board_postings          every posting seen on those boards (first/last seen, closed, linked application)
gmail_messages          every email the sync has handled, and what it did with it
gmail_suggestions       stage changes waiting for Accept / Dismiss
schema_migrations       which files in src/jobtracker/migrations have run
```

`stage` is constrained to `wishlist, applied, assessment, interview, offer, rejected, withdrawn, ghosted`. `updated_at` is maintained by a trigger. To change the schema, add the next numbered file (say `004_something.sql`) to `src/jobtracker/migrations/` and run `jobtracker migrate`.

## Development

```sh
uv sync                      # the app and the dev tools (pytest, ruff) into .venv
createdb jobtracker_test     # once
uv run pytest                # add --cov for a coverage table
uv run ruff check .          # add --fix to sort imports and apply the safe fixes
```

The tests need a running PostgreSQL. They use `postgresql:///jobtracker_test` unless `TEST_DATABASE_URL` says otherwise, and they erase everything in that database on each run, so never point it at your real tracker.

[GitHub Actions](.github/workflows/ci.yml) runs these on every pull request and every push to `main`:

- **lint:** ruff, once.
- **test:** pytest with coverage on Python 3.11 to 3.14 against PostgreSQL 18 with pgvector, plus one run against PostgreSQL 16. The run fails if coverage drops below 85%; the table is on the run's summary page.
- **test (Windows):** pytest on Windows, against the PostgreSQL that GitHub's Windows machines come with. It has no pgvector, so the resume-match tests are skipped there.
- **evals:** scores the email-sorting rules on the sample emails and fails below 80% accuracy; the table is on the run's summary page.
- **browser extension:** type-checks and builds the extension and runs its unit tests.
- **docker:** builds the image, starts it with `docker compose`, and checks that the app answers and can save an application. It also runs one resume match with the real local model.

Ruff checks for mistakes (syntax errors, undefined names, unused imports, likely bugs), import order, and outdated syntax. Line length, formatting and types are not checked.

[Dependabot](.github/dependabot.yml) opens a pull request once a month when the GitHub Actions, Python packages or Docker images have newer versions.

## Interactive docs are at `http://localhost:8765/docs`.
