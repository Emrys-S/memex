---
name: find-cite
description: Quick, verified citation-finding for one specific claim in Emrys's policy or academic writing — a footnote-filler, not a research memo. Searches his own Zotero library first (via the second-brain search), then the open web, and returns 2–4 sources, each checked against the actual text with a page or a verbatim quote where possible. Use when he asks "find me a cite for X", "what should I cite here", "I need a source for the claim that…", "is there evidence that…" for a draft, or pastes a sentence with an empty footnote. Not for checking a whole draft's existing citations, and not for open research questions that need synthesis across many sources.
---

# Find Cite

> NAS/Goose variant of the Mac skill: no local Zotero database or PDF helpers, so verification relies on the web. The Mac skill remains the full version.

Adapted from the `find-cite` skill in danepps/legal-research-skills (MIT), retargeted from
US legal scholarship to policy and social-science research on digital governance.

The deliverable is a short, ranked list of **2–4 verified sources** for one claim. Run it
inline: a few searches, roughly six or fewer documents opened, minutes not tens of minutes.
If the request needs real synthesis across many sources, or is an open question rather than
a claim needing support, say so and offer a fuller research pass instead.

## 1. Parse the request
- **Claim** — the exact sentence or proposition needing support. If he pasted a paragraph
  with a footnote marker, the claim is the sentence the footnote hangs on.
- **Kind of source** — read it off the kind of claim, not off a default:
  - **Facts and figures** ("1.1 billion people lack official ID", "40 countries have adopted
    X") → the primary or official source that produced the number (World Bank ID4D, ITU,
    UN DESA, a government register), not a paper repeating it. Give the year of the figure.
  - **What an institution decided or said** (a resolution, a strategy, a law, a summit
    outcome) → the primary document itself: UN document symbol, official journal, the
    government's own publication.
  - **Claims about the literature or arguments** ("scholars have argued…", "critics point
    to…") → peer-reviewed scholarship, plus a well-known book where it is the standard
    reference.
  - **Claims about events or practice** (a deployment, a breach, a policy shift) → reporting
    from a reputable outlet or an NGO/think-tank investigation, ideally with a primary
    document behind it.
  - **Framing or background claims** → one scholarly and one policy/grey-literature source.
  If he says which kind he wants, that controls. When the mix is a judgement call, say why
  you leaned the way you did.
- **Destination** — UNU-CPR publication, journal article, blog/op-ed, LinkedIn. It sets the
  citation format (step 4). If unstated, assume a UNU-CPR publication.
- **Constraints** — recency, region, "the canonical cite", a particular author. Honour them.

Don't ask clarifying questions unless the claim is ambiguous in a way that changes what
you'd search for. A sensible default, noted in the answer, beats a round-trip.

## 2. Search — his library first
**Library.** Use `query_second_brain` with `source: "zotero"` (or `zotero_collection` when
the topic matches one of his collections). Try two or three phrasings of the claim: the
literal wording, and the underlying concept in the vocabulary a paper would use. Results
give a title, a `zotero://` link and a ~400-character snippet; no authors, year or page.
- The library has duplicate items (same title, two keys). Treat them as one.
- An empty result does not mean he doesn't own the paper — parts of the library are still
  unindexed. If you suspect a specific item exists, check by title with the helper below.
- Also try `source: "projects"` when the claim may come from his own earlier work. If one of
  his own publications is a candidate, flag it as self-citation; it can still be the right
  cite.

The NAS has no local Zotero database or PDFs. For each library candidate, take title, `zotero://` link and snippet from the search result, then get full metadata (authors, year, venue, DOI) from Crossref (`curl -s "https://api.crossref.org/works?query.bibliographic=<title words>&rows=3"`) or the publisher page. Do not guess a missing field.

**Open web**, when the library is thin or the claim needs a primary/official source:
Google Scholar, OpenAlex, SSRN and journal sites for scholarship; UN Digital Library
(digitallibrary.un.org) and undocs.org for UN documents; World Bank Open Knowledge
Repository, OECD, ITU, UNDP and other agencies' own sites for reports and data; the issuing
government or regulator for laws and strategies. When a strong web find looks like
something he'd own, search the library again by its exact title with `query_second_brain` before treating it as new.

**Ranking.** Fit comes first: a source squarely on the claim beats a famous one that is
merely adjacent. Among sources that genuinely fit:
1. Peer-reviewed work in strong venues for the field (e.g. Big Data & Society, Information
   Systems Journal, Data & Policy, Information Technology for Development, Policy & Internet,
   Science and Public Policy, Regulation & Governance), or the primary document itself.
2. Reports from UN agencies, multilateral banks and established research institutes.
3. Think-tank, NGO and advocacy reports — fine, but say whose they are; note when an
   organisation has a stake in the claim (a vendor, a funder's own programme evaluation).
4. News reporting — only for events, and prefer outlets that link their primary sources.
5. Preprints and working papers — label them as such.

**Whose knowledge.** For claims about countries or communities in the Global South, look for
scholarship and institutions from those places as well as Northern analyses of them. If
every source you found is from the Global North for a claim about the South, say so in the
answer rather than silently delivering it.

## 3. Verify (non-negotiable)
An unverified cite never ships.

- **Exists, with correct metadata.** Confirm author, year, title and venue from the Zotero
  record, the publisher's page, or Crossref:
  `curl -s "https://api.crossref.org/works/<DOI>" | python3 -c "import json,sys; m=json.load(sys.stdin)['message']; print(m.get('title'), m.get('container-title'), m.get('issued'), [a.get('family') for a in m.get('author',[])], m.get('update-to') or '')"`
  A non-empty `update-to` can mean a correction or retraction — check it and say so.
- **Supports the claim.** Open the text, not just the snippet or abstract. Fetch the publisher or open-access full text (`curl -sL`, or the web-search skill) and `grep` it for words from the second-brain snippet, then read around the hit. If only an abstract or metadata is reachable (paywall, no extractable PDF text), say so and mark the cite partially verified; do not give a page or quote you did not see. Confirm the passage actually supports the claim —
  not a view the author is summarising in order to reject it.
- **Page and quote.** Cite the **printed** page, never the PDF page index. If the text
  carries page labels use them; otherwise read the page number from the running header or footer in the text, and if there is none, give no
  page. UN documents (A/…, S/…, E/…) are cited by **paragraph** number, not page. Quote
  only text you copied verbatim; anything else is an unquoted paraphrase.
- **Zotero metadata can be wrong.** Items imported from Google Scholar especially (e.g. a
  UN report saved as a "journal article" with a URL in the journal field). Build the
  reference from the document's own title page, not just the Zotero record.
- **Figures.** Confirm the number, its year and its unit in the source itself, and note if a
  newer edition of the dataset exists.
- Anything that fails verification is dropped or flagged plainly, never smoothed over.

## 4. Deliver
Short and paste-ready, best source first. For each:
- The **full reference** in the destination's format:
  - UNU-CPR publications: UN Editorial Manual footnote style (as in the
    `unu-cpr-publications` skill) — e.g. *Author, "Title", Journal, vol. X, no. Y (Year),
    p. Z.*; UN documents with their symbol.
  - Journal article: the journal's style if he names it; otherwise author-date (APA) with DOI.
  - Blog, op-ed or LinkedIn: a short attribution with a hyperlink.
- A **clickable link**: DOI or publisher URL, and the `zotero://` link when it's in his library.
- A **verbatim quote with page**, or a one-line paraphrase of what it supports.
- One line on **fit** (primary source / leading article / recent evidence / grey literature
  — whose / self-citation).
- **Verification basis**, honest about how thin it is: *read at the page* is full
  verification; *metadata + abstract* confirms existence only — label it partially verified
  and give no page you didn't see.

Then be candid about gaps. If nothing squarely supports the claim as written, say what the
closest source is and how it falls short, and suggest how to soften the sentence so it
matches the evidence. "The strong version of this claim isn't citable" is a useful answer.
Don't edit his draft unless he asks.

## Guardrails
- Never invent a source, author, quote, page, figure or DOI. Uncertainty is flagged plainly.
- Signals and phrasing ("see", "for example", "cf.") are suggestions; the choice is his.
- Don't send the draft text itself to external services beyond the search queries needed.
