// Runs inside the job page (injected with chrome.scripting.executeScript), so it must not use
// anything from outside this function: no imports, no module-level helpers.

export interface Grabbed {
  title: string;
  url: string;
  hostname: string;
  siteName: string;
  jsonLd: string[];
  text: string;
  fromSelection: boolean;
}

export function grabPosting(): Grabbed {
  const MAX = 30000;
  const selection = String(window.getSelection() ?? "").trim();
  const meta = document.querySelector<HTMLMetaElement>('meta[property="og:site_name"], meta[name="og:site_name"]');
  // Where the description usually lives, most specific first. The first one with real text wins.
  const places = [
    "[data-testid*='description' i]", "#job-description", ".job-description", ".jobs-description",
    "[class*='jobDescription' i]", "[class*='job-description' i]", "[class*='posting-page' i]",
    "#content", "main", "article", "[role='main']",
  ];
  let body = "";
  for (const sel of places) {
    const el = document.querySelector<HTMLElement>(sel);
    const text = (el?.innerText ?? "").trim();
    if (text.length > 400) {
      body = text;
      break;
    }
  }
  if (!body) body = (document.body?.innerText ?? "").trim();
  // If you highlighted a good chunk of the page, that is the posting.
  const fromSelection = selection.length > 200;
  const text = (fromSelection ? selection : body).replace(/\n{3,}/g, "\n\n").slice(0, MAX);
  return {
    title: document.title,
    url: location.href,
    hostname: location.hostname,
    siteName: meta?.content?.trim() ?? "",
    jsonLd: [...document.querySelectorAll('script[type="application/ld+json"]')].map((s) => s.textContent ?? ""),
    text,
    fromSelection,
  };
}
