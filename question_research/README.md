# Question research tool

Finds the questions most worth answering on Reddit, Quora and Lemmy for a topic, and shows which ones AI engines cite.

## How it works
1. `settings/<topic>.json` holds the topic, keywords, markets and relevance terms. To change subject, copy the file and edit it.
2. Collect data (run from chat through Composio): Reddit search (ScrapeCreators), Quora via Google `site:quora.com` search (Serper), AI citations (DataForSEO LLM Mentions, Google AI Overviews). Save the results as `data/<topic>_<run>.json` in the same shape as `data/cv_writing_expert_pilot.json`.
3. Lemmy needs no key: `python3 lemmy_client.py settings/<topic>.json data/lemmy_<topic>.json`.
4. Build the workbook:
   `python3 build_workbook.py --settings settings/<topic>.json --data data/<topic>_<run>.json --lemmy data/lemmy_<topic>.json --out output/<topic>.xlsx`

## Output sheets
Answer now, Cited but archived, All candidates, AI citation landscape, Settings and notes. Scoring weights are in `scoring.py` and are described in the Settings sheet.

## Known limits
Reddit archives threads after about 6 months, so most AI-cited Reddit threads cannot be commented on. DataForSEO ChatGPT data is US only. Quora is read through search results only, not scraped.
