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
