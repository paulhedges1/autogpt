"""Minimal Lemmy public API client (keyless, read-only) for question discovery.

Lemmy is federated: each instance only knows the communities it has seen, so we
search several instances and de-duplicate on the canonical post URL (ap_id).
"""
import json
import sys
import time

import requests

INSTANCES = ["lemmy.world", "lemmy.ml"]
USER_AGENT = "question-research/0.1 (read-only public search)"


def search_posts(instance, query, sort="TopYear", limit=50, page=1, timeout=25):
    resp = requests.get(
        f"https://{instance}/api/v3/search",
        params={"q": query, "type_": "Posts", "sort": sort, "limit": limit, "page": page},
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json().get("posts", [])


def collect(queries, instances=INSTANCES, sort="TopYear", limit=50, pause=1.0):
    """Return de-duplicated post rows for every query on every instance."""
    seen = {}
    for instance in instances:
        for query in queries:
            try:
                posts = search_posts(instance, query, sort=sort, limit=limit)
            except requests.RequestException as exc:
                print(f"WARN {instance} '{query}': {exc}", file=sys.stderr)
                continue
            for item in posts:
                post, counts = item["post"], item.get("counts", {})
                key = post.get("ap_id") or f"{instance}:{post['id']}"
                row = seen.setdefault(key, {
                    "title": post.get("name", ""),
                    "url": key,
                    "community": item.get("community", {}).get("name", ""),
                    "score": counts.get("score", 0),
                    "comments": counts.get("comments", 0),
                    "published": post.get("published", ""),
                    "body": (post.get("body") or "")[:300],
                    "queries": [],
                })
                row["queries"].append(query)
            time.sleep(pause)
    return list(seen.values())


if __name__ == "__main__":
    settings = json.load(open(sys.argv[1]))
    rows = collect(settings["lemmy"]["queries"], settings["lemmy"].get("instances", INSTANCES))
    json.dump(rows, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)
    print(f"{len(rows)} unique posts written to {sys.argv[2]}")
