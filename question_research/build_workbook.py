"""Build the question research workbook from a settings file plus collected data.

Usage:
  python3 build_workbook.py --settings settings/cv_writing_expert.json \
      --data data/cv_writing_expert_run2.json --lemmy data/lemmy_cv_writing_expert.json \
      --out output/cv_writing_expert_run2.xlsx
"""
import argparse
import bisect
import datetime as dt
import json
import re
from collections import Counter
from urllib.parse import quote_plus, urlparse

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import scoring
import similarity

MARKET_LABEL = {"UK": "UK", "UAE": "UAE", "SA": "Saudi Arabia"}
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")
ENGLISH_WORDS = set("the a an and of to in on for with is are was i my me it you your how what do does can should this that at be have not or if as but from by "
                    "cv resume cover letter job jobs help review rate roast need want get any tips advice format ats uk work apply applying".split())
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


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


def looks_english(title):
    letters = [c for c in title if c.isalpha()]
    if letters and sum(1 for c in letters if ord(c) < 128) / len(letters) < 0.9:
        return False
    words = re.findall(r"[a-z']+", title.lower())
    return len(words) < 4 or any(w in ENGLISH_WORDS for w in words)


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


def linkedin_date(url, date_text):
    """Exact date from the activity id in a post URL (upper bits are milliseconds since 1970), else from Google's date text."""
    m = re.search(r"activity-(\d{15,})", url or "")
    if m:
        return dt.datetime.fromtimestamp((int(m.group(1)) >> 22) / 1000, dt.timezone.utc).date(), "from post ID"
    m = re.match(r"([A-Za-z]{3}) (\d{1,2}), (\d{4})", date_text or "")
    if m and m.group(1).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))), "Google date"
    return None, ""


def build_rows(settings, data, lemmy, as_of):
    rows, by_key = [], {}

    def add(key, **kw):
        row = {"source": "", "title": "", "url": "", "community": "", "comments": None, "upvotes": None,
               "posted": None, "age_days": None, "ai_mentions": 0, "ai_volume": 0, "cited_in": [], "fresh_basis": "",
               "title_origin": "post title", "queries": "", "signals": [], "excluded": "", "link_kind": "direct", "note": ""}
        row.update(kw)
        by_key[key] = row
        rows.append(row)
        return row

    for rid, sub, title, up, com, ts in data.get("reddit", []):
        add("r:" + rid, source="Reddit", title=clean(title), community="r/" + sub, upvotes=up, comments=com,
            posted=dt.datetime.fromtimestamp(ts, dt.timezone.utc).date(), age_days=age_days(ts, as_of),
            url=f"https://www.reddit.com/r/{sub}/comments/{rid}/", created_ts=ts)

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

    def quora_link(title):
        return "https://www.quora.com/search?q=" + quote_plus(title.rstrip(". ").rstrip())

    def attach_quora(query, title, url, fresh):
        title = clean(title)
        match = by_key.get("q:" + norm(urlparse(url).path)) if url else None
        if match is None:
            stem = norm(title.rstrip(".").rstrip())[:30]
            match = next((r for r in quora_rows if stem and norm(r["title"]).startswith(stem)), None)
        if match is None:
            match = by_key.get("q:" + norm(title))
        if match is not None:
            match["queries"] = match["queries"] or query
            if fresh:
                match["fresh_basis"] = "Google past-year filter"
            return
        add("q:" + norm(title), source="Quora", title=title, url=url or quora_link(title),
            community="Quora", title_origin="search result", queries=query,
            link_kind="direct" if url else "search link", fresh_basis="Google past-year filter" if fresh else "")

    for query, title, url in data.get("quora", []):
        attach_quora(query, title, url, fresh=False)
    for query, title, url in data.get("quora_fresh", []):
        attach_quora(query, title, url, fresh=True)

    for query, title, url, date_text in data.get("linkedin", []):
        title = clean(title)
        posted, basis = linkedin_date(url, date_text)
        own = any(m.lower() in title.lower() for m in settings.get("own_post_markers", []))
        google = "https://www.google.com/search?q=" + quote_plus(f'"{title.rstrip(". ").rstrip()}" site:linkedin.com')
        add("li:" + norm(title), source="LinkedIn", title=title, url=url or google, community="LinkedIn",
            title_origin="search result", queries=query, posted=posted,
            age_days=None if posted is None else (as_of.date() - posted).days,
            fresh_basis=f"Dated {basis}" if posted else "Google past-year filter",
            link_kind="direct" if url else "search link",
            excluded="Your own LinkedIn post" if own else "")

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
        if row["source"] == "Reddit":
            row["fresh_basis"] = "Dated (estimated from thread ID)" if row["age_note"] else "Dated exactly"
        context = " ".join([row["title"], row["community"], row["queries"]])
        row["signals"] = scoring.market_signals(context, settings)
        community = row["community"].replace("r/", "").replace("c/", "")
        extended = row["source"] in ("Quora", "LinkedIn")
        row["relevant"] = scoring.is_relevant(row["title"], community, settings, bool(row["cited_in"]), row["source"] == "Lemmy") or (
            extended and scoring.has_term(row["title"], settings.get("extended_relevance_terms", [])) and not scoring.has_term(row["title"], settings["noise_terms"]))
        row["type"] = "Post or article" if row["source"] == "LinkedIn" else scoring.classify(row["title"])
        if row["relevant"] and not row["excluded"]:
            if community in settings.get("promo_communities", []):
                row["excluded"] = "Promotional or tool-vendor community"
            elif community in settings.get("non_english_communities", []) or not looks_english(row["title"]):
                row["excluded"] = "Not English"
        row["gcc_flag"] = ", ".join(filter(None, [
            "Vision 2030" if "vision 2030" in context.lower() else "",
            "Gulf topic" if "Gulf" in row["signals"] else "",
            "Cited for Gulf prompts" if any(c[0] in ("UAE", "Saudi Arabia") for c in row["cited_in"]) else ""]))

    mark_crossposts(rows)

    # similarity to AI-cited threads (estimate): reference = cited, topic-relevant titles weighted by mention count
    cited = [(r["title"], r["ai_mentions"]) for r in rows if r["cited_in"] and r["relevant"]]
    reference = similarity.Reference(cited, [r["title"] for r in rows if r["relevant"]])
    for row in rows:
        row["similarity"], row["patterns"], row["closest"] = (reference.score(row["title"]) if row["relevant"] else (0, [], ""))
        row["gap"] = answer_gap(row)
        row["bucket"] = bucket(row, settings)
        row["total"], row["parts"] = scoring.score(row, settings)
        row["open"] = open_label(row, settings)
        row["why"] = why(row)
    return rows, reference, len(cited)


def mark_crossposts(rows):
    """The same long title posted in several communities within two days is one question: keep the busiest copy."""
    groups = {}
    for r in rows:
        if r["source"] == "Reddit" and r["relevant"] and not r["excluded"] and len(norm(r["title"])) >= 20 and r.get("created_ts"):
            groups.setdefault(norm(r["title"]), []).append(r)
    for g in groups.values():
        g.sort(key=lambda r: -(r["comments"] or 0))
        dupes = [o for o in g[1:] if abs(o["created_ts"] - g[0]["created_ts"]) <= 2 * 86400]
        for other in dupes:
            other["excluded"] = f"Cross-post of {g[0]['community']} thread"
        if dupes:
            g[0]["note"] = "Also posted in " + ", ".join(o["community"] for o in dupes)


def answer_gap(row):
    if row["comments"] is None:
        return "Unknown"
    return "High" if row["comments"] <= 8 else "Medium" if row["comments"] <= 25 else "Low"


def bucket(row, settings):
    """answer = recent and can take a reply; cited_not_open = AI cites it but it is archived or undated; other = kept for reference."""
    rec = settings["recency"]
    if not row["relevant"] or row["excluded"]:
        return "other"
    age = row["age_days"]
    if row["source"] == "Reddit":
        if age is not None and age <= rec["reddit_days"]:
            return "answer"
        return "cited_not_open" if row["cited_in"] else "other"
    if row["source"] == "Quora":
        if row["fresh_basis"]:
            return "answer"
        return "cited_not_open" if row["cited_in"] else "other"
    if row["source"] == "LinkedIn":
        return "other" if age is not None and age > rec["linkedin_days"] else "answer"
    if row["source"] == "Lemmy":
        return "answer" if age is not None and age <= rec["lemmy_days"] else "other"
    return "other"


def open_label(row, settings):
    if row["source"] == "Reddit":
        limit = settings["recency"]["reddit_days"]
        text = f"Open: {row['age_days']} days old (limit {limit})" if row["age_days"] <= limit else f"Archived: {row['age_days']} days old (limit {limit})"
        return text + (f" ({row['age_note']})" if row["age_note"] else "")
    if row["source"] == "Quora":
        return "Open: within 12 months (Google date filter)" if row["fresh_basis"] else "Age not verified"
    if row["source"] == "LinkedIn":
        if row["age_days"] is not None:
            return f"Posted {row['age_days']} days ago ({row['fresh_basis'].replace('Dated ', '')})"
        return "Within 12 months (Google date filter)"
    return "Open" if (row["age_days"] or 0) <= settings["recency"]["lemmy_days"] else "Check thread"


def why(row):
    notes = []
    if row["cited_in"]:
        best = sorted(row["cited_in"], key=lambda c: -c[1])
        notes.append("Cited by Google AI Overviews: " + "; ".join(f"{m} ({n} mentions, ~{v:,} AI search volume)" for m, n, v in best))
    if row["bucket"] == "answer" and row["similarity"]:
        extra = f" ({', '.join(row['patterns'])})" if row["patterns"] else ""
        notes.append(f"Estimated similarity to AI-cited threads {row['similarity']}/100{extra}")
    if row["gap"] == "High" and row["relevant"]:
        notes.append(f"Only {row['comments']} comments, room for an expert answer")
    if row["type"] == "Review request":
        notes.append("Review request: shows expertise with a worked example")
    if row["note"]:
        notes.append(row["note"])
    if row["title_origin"] == "URL slug":
        notes.append("Title rebuilt from URL (Reddit shortens it)")
    if row["title_origin"] == "search result":
        notes.append("Found via Google search; title may be truncated")
    if row["link_kind"] == "search link":
        notes.append("Google hid the direct link, so the link opens a search for this title")
    if row["excluded"]:
        notes.append("Left out of Answer now: " + row["excluded"])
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
               "Similarity to AI-cited threads (estimate, 0-100)", "Comments", "Answer gap", "Upvotes", "Posted", "Open to replies?",
               "Relevant to topic", "Excluded because", "Link", "Why it ranks"]
    ws.append(headers)
    link_col = headers.index("Link") + 1
    for i, r in enumerate(rows, 1):
        values = ([i] if ranked else []) + [
            r["total"], r["source"], r["title"], r["type"], r["community"], ", ".join(r["signals"]) or "None",
            r["gcc_flag"] or "No", ", ".join(sorted({c[0] for c in r["cited_in"]})) or "No",
            r["ai_mentions"] or None, r["ai_volume"] or None, r["similarity"] if r["relevant"] else None,
            r["comments"], r["gap"], r["upvotes"], r["posted"], r["open"], "Yes" if r["relevant"] else "No",
            r["excluded"] or None, r["url"], r["why"]]
        ws.append(values)
        link = ws.cell(row=i + 1, column=link_col)
        if r["url"].startswith("http"):
            link.hyperlink = r["url"]
            link.font = Font(color="0563C1", underline="single")
        ws.cell(row=i + 1, column=len(values)).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=i + 1, column=headers.index("Question or title") + 1).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=i + 1, column=headers.index("Posted") + 1).number_format = "dd mmm yyyy"
    widths = ([6] if ranked else []) + [8, 10, 58, 14, 22, 13, 22, 16, 10, 12, 16, 10, 10, 9, 13, 30, 11, 28, 46, 70]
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


PROMPT_RELEVANT = re.compile(r"\b(cvs?|vitae|cover|covering|coverage letter|personal statement|application for job|star methodology)\b", re.I)
PROMPT_CLUSTERS = [
    ("Cover letter examples and meaning", re.compile(r"cover|covering|coverage letter", re.I)),
    ("CV examples and samples", re.compile(r"(example|sample).*(cv|vitae)|(cv|vitae).*(example|sample)", re.I)),
    ("CV layout and template (UK)", re.compile(r"layout|template", re.I)),
    ("How to write a CV", re.compile(r"how (do i|to) write", re.I)),
    ("Personal statement", re.compile(r"personal statement", re.I)),
    ("What is a CV letter", re.compile(r"what is a cv|cv letter", re.I)),
]


def load_prompts(path):
    """Lines: question|volume|last seen|cited domains|R/Q/L flags. Lines starting # are comments."""
    out = []
    for line in open(path, encoding="utf-8"):
        if not line.strip() or line.startswith("#"):
            continue
        q, vol, last, doms, flag = (line.rstrip("\n").split("|") + [""])[:5]
        relevant = bool(PROMPT_RELEVANT.search(q))
        cluster = next((n for n, rx in PROMPT_CLUSTERS if rx.search(q)), "Other CV or application prompt") if relevant else ""
        out.append({"question": q, "volume": int(vol), "last": last, "domains": int(doms or 0), "flag": flag, "relevant": relevant, "cluster": cluster})
    return out


def write_prompts(ws, prompts, source_note):
    ws.append(["AI prompts that mention CV topics (Google AI Overviews, UK, English)"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append([source_note])
    ws.merge_cells("A2:G2")
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[2].height = 62
    ws.append([])
    ws.append(["Topic cluster", "Prompts in cluster", "Highest AI search volume", "Example prompts"])
    for c in ws[ws.max_row]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    rel = [p for p in prompts if p["relevant"]]
    clusters = {}
    for p in rel:
        clusters.setdefault(p["cluster"], []).append(p)
    for name, items in sorted(clusters.items(), key=lambda kv: -max(i["volume"] for i in kv[1])):
        items.sort(key=lambda i: -i["volume"])
        ws.append([name, len(items), max(i["volume"] for i in items), "; ".join(i["question"] for i in items[:4])])
        ws.cell(row=ws.max_row, column=3).number_format = "#,##0"
    ws.append([])
    ws.append(["Prompt", "Cluster", "AI search volume (monthly)", "Last seen in an AI answer", "Cited domains in the answer", "Cites Reddit / Quora / LinkedIn"])
    for c in ws[ws.max_row]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    for p in sorted(rel, key=lambda i: -i["volume"]):
        ws.append([p["question"], p["cluster"], p["volume"], p["last"], p["domains"], {"R": "Reddit", "Q": "Quora", "L": "LinkedIn"}.get(p["flag"], "None seen")])
        ws.cell(row=ws.max_row, column=3).number_format = "#,##0"
    ws.append([])
    ws.append([f"Left out as not about CVs or applications: {', '.join(p['question'] for p in prompts if not p['relevant'])}."])
    for i, w in enumerate([44, 34, 24, 26, 24, 30, 10], 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def write_patterns(ws, reference, n_refs):
    ws.append(["Question patterns found in AI-cited threads (basis of the similarity estimate)"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append([f"Built from {n_refs} cited, topic-relevant threads and questions. Share is the proportion of cited threads (weighted by AI mentions) that show the pattern. This is an estimate of resemblance only; it does not predict that an engine will cite a new thread."])
    ws.append([])
    ws.append(["Pattern", "Share of cited threads"])
    for c in ws[ws.max_row]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    for name, share in sorted(reference.share.items(), key=lambda kv: -kv[1]):
        ws.append([name, round(share, 2)])
        ws.cell(row=ws.max_row, column=2).number_format = "0%"
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 24
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells("A2:H2")
    ws.row_dimensions[2].height = 48


def write_settings(ws, settings, rows, as_of, counts):
    ranked = [r for r in rows if r["relevant"] and not r["excluded"]]
    by_source = {s: sum(1 for r in ranked if r["source"] == s) for s in ("Reddit", "Quora", "LinkedIn", "Lemmy")}
    answer_by = {s: sum(1 for r in rows if r["bucket"] == "answer" and r["source"] == s) for s in ("Reddit", "Quora", "LinkedIn", "Lemmy")}
    excluded = Counter(r["excluded"].split(" of ")[0] for r in rows if r["relevant"] and r["excluded"])
    rec = settings["recency"]
    items = [
        ("Topic", settings["topic"]),
        ("Goal", settings["goal"]),
        ("Run date", as_of.strftime("%d %b %Y")),
        ("Markets", "UK, UAE, Saudi Arabia, Qatar (English only). Reddit, Quora and LinkedIn cannot filter by country, so markets are applied through community names, keywords and the Google country setting."),
        ("Freshness rules", f"Answer now only holds items that can still take a reply: Reddit posted in the last {rec['reddit_days']} days (Reddit archives threads at about 6 months); Quora and LinkedIn within {rec['quora_days']} days (Google past-year filter, or an exact date where one exists); Lemmy within {rec['lemmy_days']} days. Anything cited by AI but older goes to Cited but archived as a topic idea."),
        ("Keywords", ", ".join(settings["keywords"])),
        ("Candidates collected", f"{len(rows)} in total, {len(ranked)} relevant and not excluded (Reddit {by_source['Reddit']}, Quora {by_source['Quora']}, LinkedIn {by_source['LinkedIn']}, Lemmy {by_source['Lemmy']})."),
        ("Left out as relevant but unsuitable", ", ".join(f"{k}: {n}" for k, n in excluded.most_common()) or "None"),
        ("Sheets", f"Answer now: {counts['answer']} fresh items (Reddit {answer_by['Reddit']}, Quora {answer_by['Quora']}, LinkedIn {answer_by['LinkedIn']}, Lemmy {answer_by['Lemmy']}), ranked. Cited but archived: {counts['cited']} items AI engines cite that are archived or undated; use them as topic ideas for your own content. All candidates: everything collected. AI citation landscape: which sites AI Overviews cite most. AI prompts (UK): what people ask Google's AI about CVs, with volumes. Similarity patterns: what AI-cited threads have in common."),
        ("Scoring (out of 100)", "AI citation 45 for threads recorded as cited (10 if cited at all, up to 15 for mentions, up to 20 for AI search volume). Fresh threads that are not yet cited get up to 20 from the similarity estimate instead. Engagement 25 (rises to full marks at 25 comments, then fades above 60 because answers get buried in very busy threads; 8 if unknown); recency 10; fit for the topic 20 (topic term 10, market signal 5, intent term 5)."),
        ("Similarity estimate", "Compares each candidate's wording and question pattern with the titles of threads that Google AI Overviews cited. It is an estimate of resemblance, not evidence that an engine will cite the thread. See the Similarity patterns sheet."),
        ("Answer gap", "High means 8 or fewer comments, Medium 9 to 25, Low over 25. It is based on comment counts only; comments were not read. Quora and LinkedIn do not show counts to this tool, so those rows say Unknown."),
        ("Reddit method", "ScrapeCreators keyword search through Composio: 13 keywords for the last month (relevance), 6 keywords for the last year (newest), and 13 keywords for the last year (relevance, 2 pages). Results over 180 days old were dropped. Search results were screened by hand to remove clearly unrelated posts (films, gaming, visas, hiring ads) before being saved, then scored by the tool. Exact dates and comment counts for 25 AI-cited threads came from single-post lookups. The provider's archived flag was ignored because it contradicted post dates (for example showing a 2019 post as open)."),
        ("Quora method", "Google search with site:quora.com and the past-year filter through Serper, 10 queries across the UK, UAE and Saudi Arabia. Google hid most direct links behind redirects, so those rows link to a Quora search for the question title instead. Titles are often cut short by Google. Quora does not give dates or answer counts through this route."),
        ("LinkedIn method", "Google search with site:linkedin.com/posts and site:linkedin.com/pulse and the past-year filter through Serper, 10 queries. Dates come from the post ID in the URL where Google showed it, otherwise from Google's date text, otherwise the row only has the past-year filter as evidence. LinkedIn rows are posts and articles, so they suit commenting or topic ideas more than direct answers. Your own LinkedIn post was found and left out of the ranking."),
        ("Lemmy method", "Public Lemmy API search on lemmy.world and lemmy.ml, kept at low priority. There is no CV or resume community on Lemmy, so most hits are stray word matches. The Relevant column removes them."),
        ("AI citation method", "DataForSEO LLM Mentions (pilot run), top mentioned pages for prompts containing 'cv', Google AI Overview data for the UK, UAE and Saudi Arabia. ChatGPT data is only available for the United States, so ChatGPT was not used. The 'cv' keyword also matches car CV joints, which are marked not relevant. Cited-page data was not refreshed in this run."),
        ("GetAnyAPI AI prompts", "Two calls, US$0.18 each, Google AI Overviews, UK, 50 results each. The keyword 'cv' returned only job-board searches (Indeed, NHS Scotland jobs, CV-Library) and nothing was used. The keyword 'how to write a cv' returned real CV and cover letter prompts with monthly AI search volume, shown on the AI prompts (UK) sheet. These prompts are not linked to individual Reddit or Quora threads; they guide topics. Only 50 of 5,093 matching prompts were fetched, in volume order."),
        ("Not yet run", "People Also Ask (Serper returned none), Qatar-specific lookups, Arabic queries, Stack Exchange (dropped by request), refreshing the AI-cited page list, and reading comment text to confirm answer gaps."),
        ("Approximate spend", "Run 2 about US$0.10 on the Composio shared account (ScrapeCreators about US$0.07 for 58 search pages and post lookups, Serper about US$0.01, one earlier collection lost in a sandbox reset about US$0.03). The pilot used about US$0.81. The two GetAnyAPI calls added US$0.36. Total across the project about US$2.11 of the US$3.50 cap."),
        ("Data handling", "Em dashes in source titles were replaced with hyphens. Reddit titles are as returned, some cut at about 110 characters."),
        ("To change the topic", "Copy settings/cv_writing_expert.json, edit the topic, keywords, communities and terms, collect data, run ingest_run.py then build_workbook.py."),
    ]
    ws.append(["Setting", "Value"])
    for k, v in items:
        ws.append([k, v])
    ws.column_dimensions["A"].width = 30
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
    ap.add_argument("--prompts", help="text file of AI prompts from GetAnyAPI, see load_prompts")
    ap.add_argument("--out", required=True)
    ap.add_argument("--as-of", help="YYYY-MM-DD, default today")
    a = ap.parse_args()
    settings, data = json.load(open(a.settings)), json.load(open(a.data))
    lemmy = json.load(open(a.lemmy)) if a.lemmy else []
    as_of = dt.datetime.fromisoformat(a.as_of).replace(tzinfo=dt.timezone.utc) if a.as_of else dt.datetime.now(dt.timezone.utc)

    rows, reference, n_refs = build_rows(settings, data, lemmy, as_of)
    order = lambda r: (-r["total"], -(r["comments"] or 0))
    answer = sorted((r for r in rows if r["bucket"] == "answer"), key=order)
    cited = sorted((r for r in rows if r["bucket"] == "cited_not_open"), key=order)
    everything = sorted(rows, key=lambda r: (r["bucket"] == "other", -r["total"]))

    wb = Workbook()
    ws = wb.active
    ws.title = "Answer now"
    write_candidates(ws, answer, ranked=True)
    write_candidates(wb.create_sheet("Cited but archived"), cited, ranked=True)
    write_candidates(wb.create_sheet("All candidates"), everything, ranked=False)
    write_landscape(wb.create_sheet("AI citation landscape"), data)
    if a.prompts:
        note = ("GetAnyAPI SEO_LLM_MENTIONS, keyword 'how to write a cv', Google AI Overviews, UK, 50 of 5,093 matching prompts, ranked by AI search volume, 3 Dec 2026. "
                "Variants such as 'cover letter examples' and 'examples of covering letters' overlap, so cluster volumes should not be added together. "
                "These are what people ask Google's AI, not Reddit or Quora questions: use them to decide which topics your answers and articles should cover, then match them to the threads on Answer now. "
                "A first call with the keyword 'cv' returned only job-board searches and is not shown.")
        write_prompts(wb.create_sheet("AI prompts (UK)"), load_prompts(a.prompts), note)
    write_patterns(wb.create_sheet("Similarity patterns"), reference, n_refs)
    write_settings(wb.create_sheet("Settings and notes"), settings, rows, as_of, {"answer": len(answer), "cited": len(cited)})
    wb.save(a.out)
    print(f"{len(rows)} candidates, {len(answer)} answer now, {len(cited)} cited but not open, saved to {a.out}")


if __name__ == "__main__":
    main()
