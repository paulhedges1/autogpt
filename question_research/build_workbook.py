"""Build the question research workbook from a settings file plus collected data.

Usage:
  python3 build_workbook.py --settings settings/cv_writing_expert.json \
      --data data/cv_writing_expert_pilot.json --lemmy data/lemmy_cv_writing_expert.json \
      --out output/cv_writing_expert_pilot.xlsx
"""
import argparse
import datetime as dt
import bisect
import json
import re
from collections import Counter
from urllib.parse import urlparse

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import scoring

MARKET_LABEL = {"UK": "UK", "UAE": "UAE", "SA": "Saudi Arabia"}
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def clean(text):
    """House style: no em dashes in any output."""
    return (text or "").replace("—", " - ").replace("–", "-").strip()


def reddit_id(url):
    m = re.search(r"/comments/([a-z0-9]+)/", url)
    return m.group(1) if m else None


def slug_title(url):
    slug = urlparse(url).path.rstrip("/").split("/")[-1]
    text = re.sub(r"[-_]+", " ", slug).strip()
    text = text[:1].upper() + text[1:]
    return text + ("?" if scoring.QUESTION_START.match(text) and not text.endswith("?") else "")


def norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def make_age_estimator(reddit_rows):
    """Reddit IDs rise with time, so unknown thread ages can be estimated from threads with known dates."""
    pts = sorted((int(rid, 36), ts) for rid, _s, _t, _u, _c, ts in reddit_rows)
    ids = [p[0] for p in pts]

    def estimate(rid):
        n = int(rid, 36)
        if n < ids[0]:
            return None
        i = bisect.bisect_left(ids, n)
        if i >= len(ids):
            return pts[-1][1]
        if ids[i] == n or i == 0:
            return pts[i][1]
        (n0, t0), (n1, t1) = pts[i - 1], pts[i]
        return t0 + (t1 - t0) * (n - n0) / (n1 - n0)
    return estimate


def age_days(ts, as_of):
    return None if ts is None else (as_of - dt.datetime.fromtimestamp(ts, dt.timezone.utc)).days


def build_rows(settings, data, lemmy, as_of):
    rows, by_key = [], {}

    def add(key, **kw):
        row = {"source": "", "title": "", "url": "", "community": "", "comments": None, "upvotes": None,
               "posted": None, "age_days": None, "ai_mentions": 0, "ai_volume": 0, "cited_in": [],
               "title_origin": "post title", "queries": "", "signals": []}
        row.update(kw)
        by_key[key] = row
        rows.append(row)
        return row

    for rid, sub, title, up, com, ts in data.get("reddit", []):
        add("r:" + rid, source="Reddit", title=clean(title), community="r/" + sub, upvotes=up, comments=com,
            posted=dt.datetime.fromtimestamp(ts, dt.timezone.utc).date(), age_days=age_days(ts, as_of),
            url=f"https://www.reddit.com/r/{sub}/comments/{rid}/")

    quora_rows = []
    for market_src, pages in data.get("cited", {}).items():
        market, site = market_src.split("|")
        for url, mentions, volume in pages:
            if site == "reddit":
                rid = reddit_id(url)
                row = by_key.get("r:" + rid)
                if row is None:
                    sub = re.search(r"/r/([^/]+)/", url).group(1)
                    row = add("r:" + rid, source="Reddit", title=clean(slug_title(url)), community="r/" + sub,
                              url=f"https://www.reddit.com/r/{sub}/comments/{rid}/", title_origin="URL slug")
            else:
                key = "q:" + norm(urlparse(url).path)
                row = by_key.get(key)
                if row is None:
                    row = add(key, source="Quora", title=clean(slug_title(url)), url=url, title_origin="URL slug",
                              community="Quora")
                    quora_rows.append(row)
            row["cited_in"].append((MARKET_LABEL[market], mentions, volume))
            if mentions > row["ai_mentions"]:
                row["ai_mentions"], row["ai_volume"] = mentions, volume

    for query, title, url in data.get("quora", []):
        title = clean(title)
        match = by_key.get("q:" + norm(urlparse(url).path)) if url else None
        if match is None:
            stem = norm(title.rstrip(".").rstrip())[:30]
            match = next((r for r in quora_rows if stem and norm(r["title"]).startswith(stem)), None)
        if match is not None:
            match["queries"] = query
            continue
        add("q:" + norm(title), source="Quora", title=title, url=url or "(open via Google result)",
            community="Quora", title_origin="search result", queries=query)

    for post in lemmy or []:
        posted = post.get("published", "")[:10]
        age = (as_of.date() - dt.date.fromisoformat(posted)).days if posted else None
        add("l:" + post["url"], source="Lemmy", title=clean(post["title"]), url=post["url"],
            community="c/" + post["community"], comments=post["comments"], upvotes=post["score"],
            posted=dt.date.fromisoformat(posted) if posted else None, age_days=age, queries=", ".join(set(post["queries"])))

    estimate = make_age_estimator(data["reddit"])
    for row in rows:
        row["age_note"] = ""
        if row["source"] == "Reddit" and row["age_days"] is None:
            ts = estimate(reddit_id(row["url"] + "/"))
            row["age_days"] = 400 if ts is None else age_days(ts, as_of)
            row["age_note"] = "older than about a year" if ts is None else "estimated from thread ID"
        context = " ".join([row["title"], row["community"], row["queries"]])
        row["signals"] = scoring.market_signals(context, settings)
        row["relevant"] = scoring.is_relevant(row["title"], row["community"].replace("r/", "").replace("c/", ""), settings, bool(row["cited_in"]), row["source"] == "Lemmy")
        row["type"] = scoring.classify(row["title"])
        row["total"], row["parts"] = scoring.score(row, settings)
        row["gcc_flag"] = ", ".join(filter(None, [
            "Vision 2030" if "vision 2030" in context.lower() else "",
            "Gulf topic" if "Gulf" in row["signals"] else "",
            "Cited for Gulf prompts" if any(c[0] in ("UAE", "Saudi Arabia") for c in row["cited_in"]) else ""]))
        row["open"] = open_to_replies(row, settings)
        row["why"] = why(row)
    return rows


def open_to_replies(row, settings):
    if row["source"] == "Reddit":
        label = "Likely open" if row["age_days"] <= settings["archive_days"] else "Probably archived (over 6 months)"
        return label + (f" ({row['age_note']})" if row["age_note"] else "")
    return "Open" if row["source"] == "Quora" else ("Open" if (row["age_days"] or 0) <= 365 else "Check thread")


def why(row):
    notes = []
    if row["cited_in"]:
        best = sorted(row["cited_in"], key=lambda c: -c[1])
        notes.append("Cited by Google AI Overviews: " + "; ".join(f"{m} ({n} mentions, ~{v:,} AI search volume)" for m, n, v in best))
    if row["comments"] is not None and row["comments"] <= 20 and row["relevant"]:
        notes.append(f"Only {row['comments']} comments, room for an expert answer")
    if row["type"] == "Review request":
        notes.append("Review request: shows expertise with a worked example")
    if row["title_origin"] == "URL slug":
        notes.append("Title rebuilt from URL (Reddit shortens it); no comment count")
    if row["title_origin"] == "search result":
        notes.append("Found via Google search of Quora; title may be truncated")
    return ". ".join(notes)


def style_header(ws, widths):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for c in ws[1]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def write_candidates(ws, rows, ranked):
    headers = (["Rank"] if ranked else []) + ["Score", "Source", "Question or title", "Type", "Community", "Market signal",
               "GCC / Vision 2030 flag", "AI cited (Google AI Overviews)", "Best AI mentions", "AI search volume",
               "Comments", "Upvotes", "Posted", "Open to replies?", "Relevant to topic", "Link", "Why it ranks"]
    ws.append(headers)
    for i, r in enumerate(rows, 1):
        values = ([i] if ranked else []) + [
            r["total"], r["source"], r["title"], r["type"], r["community"], ", ".join(r["signals"]) or "None",
            r["gcc_flag"] or "No", ", ".join(sorted({c[0] for c in r["cited_in"]})) or "No",
            r["ai_mentions"] or None, r["ai_volume"] or None, r["comments"], r["upvotes"], r["posted"],
            r["open"], "Yes" if r["relevant"] else "No", r["url"], r["why"]]
        ws.append(values)
        link = ws.cell(row=i + 1, column=len(values) - 1)
        if r["url"].startswith("http"):
            link.hyperlink = r["url"]
            link.font = Font(color="0563C1", underline="single")
        ws.cell(row=i + 1, column=len(values)).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=i + 1, column=headers.index("Question or title") + 1).alignment = Alignment(wrap_text=True, vertical="top")
        for col in (headers.index("Posted") + 1,):
            ws.cell(row=i + 1, column=col).number_format = "dd mmm yyyy"
    widths = ([6] if ranked else []) + [8, 9, 58, 14, 22, 13, 22, 16, 10, 12, 10, 9, 13, 24, 11, 46, 60]
    style_header(ws, widths)


def write_landscape(ws, data):
    ws.append(["Where AI Overviews cite Reddit and Quora for generic 'cv' prompts (Google AI Overviews, English)"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(["Market", "Site", "Pages cited", "Total mentions", "Note"])
    for c in ws[2]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    totals = data.get("cited_totals", {})
    for key, label in (("UK|reddit", "Reddit"), ("UK|quora", "Quora"), ("UAE|reddit", "Reddit"), ("SA|reddit", "Reddit")):
        t = totals.get(key, {})
        market = MARKET_LABEL[key.split("|")[0]]
        note = "Includes non-CV matches such as car CV joints" if key == "UK|quora" else ""
        ws.append([market, label, t.get("pages"), t.get("mentions") if t.get("mentions") is not None else "Not recorded", note])
    ws.append([])
    ws.append(["Most cited pages overall for generic 'cv' prompts, by market"])
    ws.cell(row=ws.max_row, column=1).font = Font(bold=True, size=12)
    ws.append(["Market", "Domain", "Page", "Mentions", "AI search volume"])
    for c in ws[ws.max_row]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    for market, pages in data.get("general", {}).items():
        for url, mentions, volume in pages:
            ws.append([MARKET_LABEL[market], urlparse(url).netloc.replace("www.", ""), url, mentions, volume])
    for i, w in enumerate([14, 28, 90, 16, 18], 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def write_settings(ws, settings, rows, as_of, n_answer, n_archived):
    ranked = [r for r in rows if r["relevant"]]
    by_source = {s: sum(1 for r in ranked if r["source"] == s) for s in ("Reddit", "Quora", "Lemmy")}
    items = [
        ("Topic", settings["topic"]),
        ("Goal", settings["goal"]),
        ("Run date", as_of.strftime("%d %b %Y")),
        ("Markets", "UK, UAE, Saudi Arabia, Qatar (English only). Reddit and Quora cannot filter by country, so markets are applied through community names, keywords and DataForSEO location settings."),
        ("Keywords", ", ".join(settings["keywords"])),
        ("Reddit communities proposed", ", ".join("r/" + c for c in settings["reddit_communities_to_check"]) + ". The pilot used keyword searches, not these communities directly."),
        ("Reddit communities that produced relevant results", ", ".join(f"{c} ({n})" for c, n in Counter(r["community"] for r in ranked if r["source"] == "Reddit").most_common(12))),
        ("Lemmy search terms", ", ".join(settings["lemmy"]["queries"]) + " on " + ", ".join(settings["lemmy"]["instances"])),
        ("Candidates collected", f"{len(rows)} in total, {len(ranked)} relevant to the topic (Reddit {by_source['Reddit']}, Quora {by_source['Quora']}, Lemmy {by_source['Lemmy']})"),
        ("Sheets", f"Answer now: {n_answer} relevant threads and questions that can still take a reply, ranked. Cited but archived: {n_archived} Reddit threads that AI engines cite but that are probably locked; use them as topic ideas for your own content. All candidates: everything collected, with a Relevant column. AI citation landscape: which sites AI Overviews cite most."),
        ("Scoring (out of 100)", "AI citation 45 (10 if cited at all, up to 15 for number of mentions, up to 20 for AI search volume); engagement 25 (comment count, log scale; 8 if unknown); recency 10; fit for the topic 20 (topic term 10, market signal 5, intent term 5)."),
        ("Open to replies?", "Reddit archives threads after about 6 months, so older cited threads usually cannot take new comments. Where a thread's date is unknown it is estimated from its ID, which is approximate. Archived threads still show what AI engines favour, so write the answer elsewhere and link to it."),
        ("Reddit method", "ScrapeCreators keyword search through Composio, 7 queries, 25 results each, last 12 months, sorted by relevance. The 125 posts with the highest engagement (comments plus a share of upvotes) were kept out of 167 unique results, so some lower-engagement relevant posts were dropped."),
        ("Quora method", "Google search with site:quora.com through Serper, no scraping of Quora. Promotional and spam results were left out. Many links are Google redirects, so those rows have no direct link."),
        ("Lemmy method", "Public Lemmy API search on lemmy.world and lemmy.ml. There is no CV or resume community on Lemmy, so most hits are stray word matches. The Relevant column removes them."),
        ("AI citation method", "DataForSEO LLM Mentions, top mentioned pages for prompts containing 'cv', Google AI Overview data for the UK, UAE and Saudi Arabia. ChatGPT data is only available for the United States, so ChatGPT was not used. The 'cv' keyword also matches car CV joints, which are marked not relevant."),
        ("Not yet run", "People Also Ask (OpenWeb Ninja is not available on the shared account; Serper returned none), ChatGPT and Perplexity spot checks (GetAnyAPI price contract unavailable), Qatar lookups, and Arabic queries."),
        ("Approximate spend", "About US$0.81: DataForSEO about US$0.80 (7 lookups) and Composio shared account charges about US$0.01. ScrapeCreators used 7 result pages (balance not shown)."),
        ("Data handling", "Em dashes in source titles were replaced with hyphens. Reddit titles shown are as returned, and some are cut at about 110 characters."),
        ("To change the topic", "Copy settings/cv_writing_expert.json, edit the topic, keywords, communities and terms, then collect data and run build_workbook.py with the new file."),
    ]
    ws.append(["Setting", "Value"])
    for k, v in items:
        ws.append([k, v])
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 130
    for c in ws[1]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    for row in ws.iter_rows(min_row=2):
        row[0].font = Font(bold=True)
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
        row[0].alignment = Alignment(vertical="top")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--settings", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--lemmy")
    ap.add_argument("--out", required=True)
    ap.add_argument("--as-of", help="YYYY-MM-DD, default today")
    a = ap.parse_args()
    settings, data = json.load(open(a.settings)), json.load(open(a.data))
    lemmy = json.load(open(a.lemmy)) if a.lemmy else []
    as_of = dt.datetime.fromisoformat(a.as_of).replace(tzinfo=dt.timezone.utc) if a.as_of else dt.datetime.now(dt.timezone.utc)

    rows = build_rows(settings, data, lemmy, as_of)
    order = lambda r: (-r["total"], -(r["comments"] or 0))
    relevant = [r for r in rows if r["relevant"]]
    archived = sorted((r for r in relevant if r["open"].startswith("Probably archived")), key=order)
    ranked = sorted((r for r in relevant if not r["open"].startswith("Probably archived")), key=order)
    everything = sorted(rows, key=lambda r: (not r["relevant"], -r["total"]))

    wb = Workbook()
    ws = wb.active
    ws.title = "Answer now"
    write_candidates(ws, ranked, ranked=True)
    write_candidates(wb.create_sheet("Cited but archived"), archived, ranked=True)
    write_candidates(wb.create_sheet("All candidates"), everything, ranked=False)
    write_landscape(wb.create_sheet("AI citation landscape"), data)
    write_settings(wb.create_sheet("Settings and notes"), settings, rows, as_of, len(ranked), len(archived))
    wb.save(a.out)
    print(f"{len(rows)} candidates, {len(ranked)} relevant, saved to {a.out}")


if __name__ == "__main__":
    main()
