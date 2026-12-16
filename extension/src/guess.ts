// Work out the company and role from what a job page says about itself. Pure functions, no browser APIs,
// so they can be tested with plain strings.

export interface Guess {
  company: string;
  role: string;
  location: string;
}

export interface PageFacts {
  title: string;
  hostname: string;
  siteName: string;      // <meta property="og:site_name">
  jsonLd: string[];      // the text of every <script type="application/ld+json">
}

const clean = (s: unknown): string => (typeof s === "string" ? s.replace(/\s+/g, " ").trim() : "");

/** Many job pages embed a schema.org JobPosting. When one is there it is the most reliable source. */
export function fromJsonLd(blocks: string[]): Partial<Guess> {
  for (const block of blocks) {
    let data: unknown;
    try {
      data = JSON.parse(block);
    } catch {
      continue;
    }
    const queue: unknown[] = [data];
    while (queue.length) {
      const node = queue.shift();
      if (Array.isArray(node)) {
        queue.push(...node);
        continue;
      }
      if (!node || typeof node !== "object") continue;
      const obj = node as Record<string, unknown>;
      if (Array.isArray(obj["@graph"])) queue.push(...obj["@graph"]);
      const type = obj["@type"];
      if (type !== "JobPosting" && !(Array.isArray(type) && type.includes("JobPosting"))) continue;
      const org = obj["hiringOrganization"] as Record<string, unknown> | string | undefined;
      const place = [obj["jobLocation"]].flat()[0] as Record<string, unknown> | undefined;
      const address = (place?.["address"] ?? {}) as Record<string, unknown> | string;
      const location =
        typeof address === "string"
          ? clean(address)
          : [address["addressLocality"], address["addressRegion"]].map(clean).filter(Boolean).join(", ");
      return {
        role: clean(obj["title"]),
        company: typeof org === "string" ? clean(org) : clean(org?.["name"]),
        location,
      };
    }
  }
  return {};
}

const BOARDS = /\s*[|\-–—]\s*(linkedin|indeed(\.com)?|glassdoor|handshake|wellfound|greenhouse|lever|ashby|careers?|jobs?)\s*$/i;

/** Company and role from the page title, for pages without a JobPosting block. */
export function fromTitle(title: string, hostname: string, siteName: string): Guess {
  const site = clean(siteName);
  let t = clean(title).replace(BOARDS, "");
  let m: RegExpMatchArray | null;
  if ((m = t.match(/^Job Application for (.+) at (.+)$/i))) return { role: clean(m[1]), company: clean(m[2]), location: "" };
  if ((m = t.match(/^(.+?) hiring (.+?) in (.+)$/i))) return { company: clean(m[1]), role: clean(m[2]), location: clean(m[3]) };
  if ((m = t.match(/^(.+?) (?:at|@) (.+)$/i))) return { role: clean(m[1]), company: clean(m[2]), location: "" };
  const parts = t.split(/\s+[|\-–—]\s+/).map(clean).filter(Boolean);
  if (parts.length >= 2) {
    const first = parts[0]!, last = parts[parts.length - 1]!;
    // Lever titles read "Company - Role"; most others put the company last.
    const companyFirst = /(^|\.)lever\.co$/i.test(hostname) || (site !== "" && first.toLowerCase() === site.toLowerCase());
    return companyFirst
      ? { company: first, role: parts.slice(1).join(" - "), location: "" }
      : { company: last, role: parts.slice(0, -1).join(" - "), location: "" };
  }
  return { company: site, role: t, location: "" };
}

export function guess(page: PageFacts): Guess {
  const ld = fromJsonLd(page.jsonLd);
  const title = fromTitle(page.title, page.hostname, page.siteName);
  return {
    company: ld.company || title.company,
    role: ld.role || title.role,
    location: ld.location || title.location,
  };
}

/** The same address for the same posting: no fragment, no tracking parameters, no trailing slash. */
export function normalizeUrl(url: string): string {
  try {
    const u = new URL(url);
    u.hash = "";
    for (const key of [...u.searchParams.keys()]) {
      if (/^(utm_|gh_src$|source$|ref$|refId$|trk|trackingId$|lever-source)/i.test(key)) u.searchParams.delete(key);
    }
    return u.toString().replace(/\/$/, "");
  } catch {
    return url.trim();
  }
}
