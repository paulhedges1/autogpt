"""Turn the compact text files saved from a chat collection run into one data JSON.

Reddit lines:   id|subreddit|title|score|comments|created_utc   (title may contain '|')
Quora lines:    query||title||url||date
LinkedIn lines: query||title||url||date
Usage: python3 ingest_run.py --base data/<pilot>.json --reddit data/<run>_reddit.txt --quora ... --linkedin ... --out data/<run>.json
"""
import argparse
import json


def read_reddit(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if not line.strip():
            continue
        parts = line.split("|")
        rid, sub = parts[0], parts[1]
        score, comments, ts = parts[-3:]
        rows.append([rid, sub, "|".join(parts[2:-3]).strip(), int(score), int(comments), int(ts)])
    return rows


def read_split(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if line.strip():
            q, title, url, date = (line.split("||") + ["", "", ""])[:4]
            rows.append([q, title, url, date])
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--reddit", required=True)
    ap.add_argument("--quora")
    ap.add_argument("--linkedin")
    ap.add_argument("--dated")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    data = json.load(open(a.base))
    seen = {r[0] for r in data["reddit"]}
    new = [r for r in read_reddit(a.reddit) if r[0] not in seen]
    data["reddit"] += new
    if a.dated:  # exact dates for cited threads: id|subreddit|title|score|comments|created_utc
        for r in read_reddit(a.dated):
            if r[0] not in {x[0] for x in data["reddit"]}:
                data["reddit"].append(r)
    data["quora_fresh"] = [r[:3] for r in read_split(a.quora)] if a.quora else []
    data["linkedin"] = read_split(a.linkedin) if a.linkedin else []
    json.dump(data, open(a.out, "w"), ensure_ascii=False)
    print(f"reddit {len(data['reddit'])} (+{len(new)} new), quora fresh {len(data['quora_fresh'])}, linkedin {len(data['linkedin'])}")


if __name__ == "__main__":
    main()
