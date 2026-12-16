# Evaluations

Two parts of the tracker make judgment calls, and each has a test that measures how often it is right:

| What | Command | Needs | Runs in CI |
| --- | --- | --- | --- |
| [Gmail sync: sorting emails into kinds](#evaluating-the-gmail-syncs-email-sorting) | `jobtracker eval-email` | nothing (the rules run locally) | yes, on `evals/sample-emails/` |
| ["Fill from a job posting"](#evaluating-fill-from-a-job-posting) | `jobtracker eval-extract` | an AI key | no: every posting is a paid API call. Its code is covered by the unit tests. |

Both follow the same rules: the right answers are written down by a person before looking at any output, real data stays on your machine, and the reports give an interval as well as a percentage.

# Evaluating the Gmail sync's email sorting

The sync decides what each email is with hand-written rules ([classify.py](../src/jobtracker/classify.py)): `applied`, `assessment`, `assessment_done`, `interview`, `offer`, `rejected`, `viewed`, or `other` for everything it should ignore. `jobtracker eval-email` runs those same rules over emails whose kind you have written down, and reports precision and recall for each kind.

## Build a test set from your own mail

```fish
uv run jobtracker eval-email-fetch evals/emails --since 2026-06-01
```

This uses the Gmail settings the sync already has. It saves each matching email as `evals/emails/ID.json` and adds a row for it to `evals/emails/labels.csv`. The folder is in `.gitignore`: these are your real emails. Harper digests and mail you sent are left out, because the rules never see them.

Open `labels.csv` in a spreadsheet and fill in the `label` column, using the `date`, `from` and `subject` columns to recognize each email (open the `.json` when the subject isn't enough). Do this **before** you run the eval, for the same reason as with postings. Rows with a blank label are skipped. Running the fetch again later adds new emails and never changes a label you wrote.

How to label the awkward ones:

- Label what the email **is**, not what the rules will probably say.
- An invitation to a coding test, a questionnaire with a score, or a one-way recorded video is `assessment`. A conversation with a person, or scheduling one, is `interview`.
- "Under review" and "still in our pipeline" updates, security codes, reminders to finish an application you haven't submitted, withdrawal confirmations, job alerts, newsletters and event invitations are all `other`.
- A confirmation that also invites you to a test is `assessment`: it's the later stage.

A few hundred emails is a good size. Rare kinds stay rare (most people have many confirmations and few offers), so the report marks every kind with fewer than 5 examples.

## Run it

```fish
uv run jobtracker eval-email evals/emails
uv run jobtracker eval-email evals/sample-emails --min-accuracy 80   # what CI runs
```

It prints a summary that contains only counts and percentages, so it is safe to paste into the README. The full report, which lists every miss by subject line, is written to `report.md` inside the test-set folder and stays there.

## Reading the report

- **Precision** for a kind: of the emails the rules called `rejected`, the share that really were. Low precision means false alarms, such as a tracker that marks a live application as rejected.
- **Recall** for a kind: of the emails that really were rejections, the share the rules caught. Low recall means missed updates.
- **Macro F1** averages the kinds equally, so one rare kind done badly shows up. **Accuracy** counts emails, so it mostly reflects the common kinds. The interval on accuracy comes from resampling emails.
- **Mix-ups** shows which kind gets mistaken for which. That table is where to look before changing a rule.

When you change a rule because of a miss, the same emails can no longer tell you how good the rules are on mail they haven't seen. Fetch newer mail, label it, and score that.

## The sample emails

`evals/sample-emails/` holds 28 invented emails, at least one of every kind, including some written to be awkward. CI runs the eval on them and fails if accuracy drops below 80%, which catches a rule change that breaks something. They say little about accuracy on real mail.

# Evaluating "Fill from a job posting"

`jobtracker eval-extract` measures how often the AI fills each field correctly, on postings whose right answers you wrote down by hand. It tests the same code path the app uses, including the clean-up step that drops invalid values.

## Build a test set

1. Make a folder, `evals/postings/`. It is in `.gitignore`: real postings are other people's text, so keep them on your machine and share the report instead.
2. Save each posting as its own `.txt` file, pasted exactly as you would paste it into the app.
3. Run `jobtracker eval-labels evals/postings`. It creates a blank `.json` beside each new `.txt`.
4. Fill in each `.json` from the posting, **before** you look at any model output. Labels written after seeing the answers drift toward them.

```json
{
  "as_of": "2026-12-14",
  "expected": {
    "company": ["Fennel & Co.", "Fennel"],
    "role": "Technology Consulting Analyst",
    "type": "Full-time",
    "sector": "Consulting",
    "location": "New York, NY",
    "mode": "Hybrid",
    "salary": "$95k",
    "deadline": "",
    "url": ""
  }
}
```

- `""` means the posting doesn't state it. The model is then marked wrong if it fills the field in.
- A list means any of those answers is right. Use it for a company's short and long names, or a title with and without its year.
- Delete a field to leave it unscored, for instance when the posting is truly ambiguous.
- `as_of` is the date the model is told is "today", so "apply by Friday" resolves the same way every run.
- `type`, `sector` and `mode` take the same values as the app's dropdowns. `deadline` is `YYYY-MM-DD`.

Aim for 30 or more postings, and include awkward ones: several locations, no pay listed, a job board's wrapper text, a deadline given as a weekday.

## Run it

```fish
uv run jobtracker eval-extract evals/postings              # every AI that has a key
uv run jobtracker eval-extract evals/postings --ai claude  # just one
uv run jobtracker eval-extract evals/postings --limit 3    # a cheap trial run
```

It prints a summary and writes two files to `evals/results/`: a Markdown report that lists every miss, and the raw outcomes as JSON. Each posting is one API call per AI.

## What is compared

Formatting differences don't count as errors:

| Field | Counted as the same |
| --- | --- |
| company | case, punctuation, a leading "The", endings such as Inc., LLC, Corp. and & Co. |
| role | case, punctuation and spacing |
| location | case, punctuation, a trailing country or ZIP code, a state's full name or its abbreviation |
| salary | the amounts and the pay period: `$135,000.00-$155,000.00` equals `$135k-155k` |
| url | case and a trailing slash |
| type, sector, mode, deadline | exact match only |

Each field of each posting gets one of four results: **correct**, **wrong** (a different value), **missed** (left blank) or **invented** (filled in although the posting doesn't say). A call that fails or returns no JSON is listed under "Failed calls", and none of its fields count as correct.

## Reading the report

- **Fields correct** is the headline number, with a 95% interval. The interval comes from resampling whole postings (a bootstrap), because fields in the same posting tend to succeed or fail together, and treating them as independent would make the interval too narrow.
- **Invented values** is the number to watch for a tracker: a wrong deadline is worse than a blank one.
- **Claude vs ChatGPT** compares both on the same postings. If its interval includes 0, the test set is too small to say one is better.
- The **prompt** code changes whenever the extraction prompt changes, so you can tell which prompt a saved report belongs to.

## The sample set

`evals/sample/` holds four postings from invented companies. They show the file format and give the tests something to load. They are far too few, and too tidy, to say anything about accuracy.
