import assert from "node:assert/strict";
import { test } from "node:test";

import { fromJsonLd, fromTitle, guess, normalizeUrl } from "../src/guess.js";

test("a JobPosting block gives company, role and location", () => {
  const block = JSON.stringify({
    "@context": "https://schema.org", "@type": "JobPosting", title: " Machine Learning  Intern ",
    hiringOrganization: { "@type": "Organization", name: "Harborline" },
    jobLocation: [{ "@type": "Place", address: { addressLocality: "New York", addressRegion: "NY" } }],
  });
  assert.deepEqual(fromJsonLd(["not json", block]), { role: "Machine Learning Intern", company: "Harborline", location: "New York, NY" });
});

test("a JobPosting inside @graph or an array is found, and other types are ignored", () => {
  const graph = JSON.stringify({ "@graph": [{ "@type": "WebSite", name: "x" }, { "@type": ["JobPosting"], title: "Data Engineer", hiringOrganization: "Pinecrest" }] });
  assert.deepEqual(fromJsonLd([graph]), { role: "Data Engineer", company: "Pinecrest", location: "" });
  assert.deepEqual(fromJsonLd([JSON.stringify([{ "@type": "Organization", name: "x" }])]), {});
});

test("titles in the shapes job boards use", () => {
  const t = (title: string, host = "example.com", site = "") => { const g = fromTitle(title, host, site); return [g.company, g.role]; };
  assert.deepEqual(t("Job Application for Software Engineer Intern at Harborline"), ["Harborline", "Software Engineer Intern"]);
  assert.deepEqual(t("Quillmark hiring Frontend Engineer in New York, NY | LinkedIn"), ["Quillmark", "Frontend Engineer"]);
  assert.deepEqual(t("Data Engineer I at Pinecrest | Careers"), ["Pinecrest", "Data Engineer I"]);
  assert.deepEqual(t("Pinecrest - Data Engineer I", "jobs.lever.co"), ["Pinecrest", "Data Engineer I"]);
  assert.deepEqual(t("Flight Software Engineer - Intern | Ridgeback Aerospace"), ["Ridgeback Aerospace", "Flight Software Engineer - Intern"]);
  assert.deepEqual(t("Ridgeback Aerospace | Flight Software Engineer", "ridgeback.example", "Ridgeback Aerospace"), ["Ridgeback Aerospace", "Flight Software Engineer"]);
  assert.deepEqual(t("Software Engineer", "careers.copperline.example", "Copperline"), ["Copperline", "Software Engineer"]);
});

test("the JobPosting block wins over the title, and the title fills what it lacks", () => {
  const g = guess({ title: "Careers - Apply now | Harborline", hostname: "harborline.example", siteName: "",
                    jsonLd: [JSON.stringify({ "@type": "JobPosting", title: "ML Intern" })] });
  assert.deepEqual(g, { company: "Harborline", role: "ML Intern", location: "" });
});

test("the same posting gets the same address", () => {
  assert.equal(normalizeUrl("https://jobs.lever.co/acme/1/?utm_source=x&lever-source=LinkedIn#apply"), "https://jobs.lever.co/acme/1");
  assert.equal(normalizeUrl("https://boards.example/jobs?id=7&gh_src=abc"), "https://boards.example/jobs?id=7");
  assert.equal(normalizeUrl(" not a url "), "not a url");
});
