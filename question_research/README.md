# Question research tool

Finds the questions most worth answering on Reddit, Quora and Lemmy for a topic, and shows which ones AI engines cite.

## How it works
1. `settings/<topic>.json` holds the topic, keywords, markets and relevance terms. To change subject, copy the file and edit it.
2. Collect data (run from chat through Composio): Reddit search (ScrapeCreators, month and year timeframes, then single-post lookups for exact dates of AI-cited threads), Quora and LinkedIn via Google `site:` search with the past-year filter (Serper), AI citations (DataForSEO LLM Mentions, Google AI Overviews). Save compact text files (`data/<run>_reddit.txt`, `_quora.txt`, `_linkedin.txt`, `_dated.txt`) and merge them with `python3 ingest_run.py --base data/<pilot>.json --reddit ... --quora ... --linkedin ... --dated ... --out data/<run>.json`.
3. Lemmy needs no key: `python3 lemmy_client.py settings/<topic>.json data/lemmy_<topic>.json`.
4. Build the workbook:
   `python3 build_workbook.py --settings settings/<topic>.json --data data/<topic>_<run>.json --lemmy data/lemmy_<topic>.json --out output/<topic>.xlsx`

## Output sheets
Answer now (only items that can still take a reply: Reddit under 180 days, Quora and LinkedIn within 12 months), Cited but archived (topic ideas), All candidates, AI citation landscape, Similarity patterns, Settings and notes. Scoring weights are in `scoring.py`; the similarity estimate is in `similarity.py` and is labelled as an estimate in the workbook. Cross-posts, promotional communities and non-English titles are left out of Answer now and listed in All candidates with the reason.

## Known limits
Reddit archives threads after about 6 months, so most AI-cited Reddit threads cannot be commented on. DataForSEO ChatGPT data is US only. Quora and LinkedIn are read through Google search results only, not scraped, and Google hides many direct links, so those rows link to a search for the title. The Reddit provider's archived flag was inconsistent with post dates, so age is judged by date alone. Comment text is not read, so the answer-gap flag uses comment counts only.
