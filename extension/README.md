# Job Tracker browser extension

Adds a toolbar button that saves the job posting you're looking at to your tracker's wishlist: company, role, location when the page states it, the link, and the posting's text (so it is ready for Resume fit).

## Install

It isn't in a web store; you load it from this folder.

```sh
cd extension
npm ci
npm run build
```

Then in Chrome (or Edge, Brave, Arc): open `chrome://extensions`, turn on **Developer mode**, press **Load unpacked**, and choose `extension/dist`. Pin the extension to the toolbar. After pulling a new version, run `npm run build` again and press the reload arrow on the extension's card.

## Use

1. Open a job posting and click the extension's button.
2. Check the company and role it found. If you highlight part of the page first, only your selection is saved as the posting text.
3. **Save to wishlist.** If that link is already on your board, it says so and doesn't add it twice.

**Fill details with AI** appears when your tracker has an AI key set up. It runs the tracker's own "Fill from posting" on the page text.

The tracker must be running. It is expected at `http://localhost:8765`; change that under **Tracker address** in the popup.

## How it works

- `src/grab.ts` runs in the page: it takes the description from the usual containers (falling back to the whole page), the page title, and any schema.org `JobPosting` block.
- `src/guess.ts` turns those into a company and role. The `JobPosting` block wins when there is one; otherwise it reads the title ("Role at Company", "Company - Role" on Lever, and so on).
- `src/popup.ts` talks to the tracker's API: `GET /api/applications` to spot a duplicate, then `PUT /api/applications/{id}`.

Permissions: it can read the tab you click it on (`activeTab`), and it can talk to `localhost` / `127.0.0.1`. It contacts nothing else.

## Limits

- A tracker protected with `JOBTRACKER_PASSWORD`, or reachable only at another address than localhost, isn't supported.
- Pages that load the description inside a frame from another site (some Workday and iCIMS pages) come through thin; highlight the text first, or paste it into the tracker.
- Firefox isn't tested.

## Develop

`npm test` type-checks, builds and runs the tests for `guess.ts`.
