// The popup: reads the page in the current tab, lets you fix the company and role, and saves the
// posting to the tracker's wishlist over its local API.

import { grabPosting, type Grabbed } from "./grab.js";
import { guess, normalizeUrl } from "./guess.js";

const DEFAULT_BASE = "http://localhost:8765";
const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const company = $<HTMLInputElement>("company"), role = $<HTMLInputElement>("role"), base = $<HTMLInputElement>("base");
const save = $<HTMLButtonElement>("save"), ai = $<HTMLButtonElement>("ai"), status = $<HTMLDivElement>("status");

let page: Grabbed | null = null;
let extra: Record<string, string> = {};      // location, type, ... from the page or from the tracker's AI

function say(text: string, bad = false): void {
  status.textContent = text;
  status.classList.toggle("bad", bad);
}

function baseUrl(): string {
  return (base.value.trim() || DEFAULT_BASE).replace(/\/+$/, "");
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(baseUrl() + path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error(`Couldn't reach the tracker at ${baseUrl()}. Is it running?`);
  }
  if (res.status === 401) throw new Error("This tracker asks for a password, which the extension can't supply.");
  if (!res.ok) {
    const detail = await res.json().then((j: { detail?: unknown }) => j.detail, () => undefined);
    throw new Error(typeof detail === "string" ? detail : `The tracker answered ${res.status}.`);
  }
  return (await res.json()) as T;
}

async function readPage(): Promise<void> {
  // popup.html?tab=ID reads a given tab instead of the current one: used when the popup is opened
  // as a page of its own, and by the browser test.
  const wanted = Number(new URLSearchParams(location.search).get("tab"));
  const [tab] = wanted ? [await chrome.tabs.get(wanted)] : await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id || !/^https?:/.test(tab.url ?? "")) {
    say("Open a job posting in this tab first.", true);
    return;
  }
  try {
    const [shot] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: grabPosting });
    page = (shot?.result as Grabbed | undefined) ?? null;
  } catch {
    page = null;
  }
  if (!page) {
    say("This page can't be read. Copy the posting into the tracker instead.", true);
    return;
  }
  const g = guess(page);
  company.value = g.company;
  role.value = g.role;
  if (g.location) extra["location"] = g.location;
  save.disabled = false;
  say(`${page.text.length.toLocaleString()} characters of ${page.fromSelection ? "your selection" : "the page"} will be saved as the posting text.`);
  // Offer the tracker's AI only if it has one set up. A tracker that isn't running is reported on Save.
  call<{ extract: boolean }>("GET", "/api/config").then((c) => { ai.hidden = !c.extract; }, () => {});
}

async function fillWithAi(): Promise<void> {
  if (!page) return;
  ai.disabled = true;
  say("Reading the posting…");
  try {
    const r = await call<Record<string, string>>("POST", "/api/extract", { text: page.text });
    if (r["company"]) company.value = r["company"];
    if (r["role"]) role.value = r["role"];
    extra = { ...extra, ...Object.fromEntries(Object.entries(r).filter(([k, v]) => v && k !== "company" && k !== "role" && k !== "url")) };
    say("Filled in. Check the company and role, then save.");
  } catch (e) {
    say((e as Error).message, true);
  }
  ai.disabled = false;
}

async function saveToWishlist(): Promise<void> {
  if (!page) return;
  if (!company.value.trim()) {
    company.focus();
    say("Add the company name first.", true);
    return;
  }
  save.disabled = true;
  say("Saving…");
  try {
    const url = normalizeUrl(page.url);
    const apps = await call<{ company: string; role: string; url: string }[]>("GET", "/api/applications");
    const twin = apps.find((a) => a.url && normalizeUrl(a.url) === url);
    if (twin) {
      say(`Already on your board: ${twin.company}${twin.role ? " – " + twin.role : ""}.`);
      return;
    }
    const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    await call("PUT", `/api/applications/${crypto.randomUUID()}`, {
      ...extra,
      company: company.value.trim(),
      role: role.value.trim(),
      stage: "wishlist",
      url,
      posting: page.text,
      source: "Browser extension",
      events: [{ date: today, kind: "note", text: "Saved from the browser" }],
    });
    say("Saved to your wishlist.");
  } catch (e) {
    say((e as Error).message, true);
    save.disabled = false;
  }
}

async function main(): Promise<void> {
  const stored = await chrome.storage.sync.get({ base: DEFAULT_BASE });
  base.value = String(stored["base"] ?? DEFAULT_BASE);
  base.addEventListener("change", () => void chrome.storage.sync.set({ base: baseUrl() }));
  save.addEventListener("click", () => void saveToWishlist());
  ai.addEventListener("click", () => void fillWithAi());
  await readPage();
}

void main();
