#!/usr/bin/env python3
"""
FoodGawker Domain Scraper v4
-----------------------------
Direct API: https://admin.foodgawker.com/api/posts.php
No Cloudflare bypass needed — plain requests works fine.

Install:  pip3 install requests
Run:      python3 foodgawker_scraper.py
Background: nohup python3 foodgawker_scraper.py > scraper.log 2>&1 &
Monitor:  tail -f scraper.log
"""

import csv
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import unquote, urlparse
import requests

# ─────────────────────────────────────────────
# SETTINGS
# ─────────────────────────────────────────────
TOTAL_PAGES   = 35030
PER_PAGE      = 24
DELAY         = 2
OUTPUT_FILE   = "food_blog_domains.csv"
SAVE_EVERY    = 50
RESUME        = True
PROGRESS_FILE = "scraper_progress.json"
API_URL       = "https://admin.foodgawker.com/api/posts.php"
SORT          = "latest"
# ─────────────────────────────────────────────

HEADERS = {
    "Accept":          "application/json, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "identity",        # force plain uncompressed response
    "Referer":         "https://foodgawker.com/",
    "Origin":          "https://foodgawker.com",
    "User-Agent":      "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36",
}


def get_domain(url: str) -> str:
    """Extract clean root domain from any URL."""
    try:
        url = unquote(url)
        netloc = urlparse(url).netloc.lower()
        netloc = re.sub(r"^www\.", "", netloc)
        if not netloc or "." not in netloc or "foodgawker" in netloc:
            return ""
        return netloc
    except Exception:
        return ""


def domains_from_posts(posts: list) -> list:
    """Pull blog domain out of each post's recipe_link tracking URL."""
    domains = []
    for post in posts:
        link = post.get("recipe_link", "")
        if not link:
            continue
        if "/track/" in link:
            try:
                # Format: .../track/{post_id}/{encoded_blog_url}
                after = link.split("/track/")[1]
                encoded = "/".join(after.split("/")[1:])
                d = get_domain(encoded)
            except Exception:
                d = ""
        else:
            d = get_domain(link)
        if d:
            domains.append(d)
    return domains


def fetch(session, page: int):
    """Fetch one API page. Returns (domains, total_pages, error)."""
    try:
        r = session.get(
            API_URL,
            params={"page": page, "per_page": PER_PAGE, "sort": SORT},
            timeout=30,
        )
        if r.status_code == 429:
            return [], 0, "rate_limited"
        if r.status_code == 403:
            return [], 0, "blocked_403"
        if r.status_code == 404:
            return [], 0, "end_of_pages"
        if r.status_code != 200:
            return [], 0, f"http_{r.status_code}"

        total = int(r.headers.get("x-wp-totalpages", TOTAL_PAGES))
        # Manually decompress if needed (brotli/gzip not auto-decoded)
        import zlib, gzip
        raw = r.content
        text = None

        # Try plain text first
        try:
            t = raw.decode("utf-8")
            if t.strip() and (t.strip()[0] in "[{"):
                text = t
        except Exception:
            pass

        # Try gzip
        if not text:
            try:
                text = gzip.decompress(raw).decode("utf-8")
            except Exception:
                text = None

        # Try zlib wbits 16 (gzip variant)
        if not text:
            try:
                text = zlib.decompress(raw, 16 + zlib.MAX_WBITS).decode("utf-8")
            except Exception:
                text = None

        # Try brotli
        if not text:
            try:
                import brotli
                text = brotli.decompress(raw).decode("utf-8")
            except Exception:
                text = None

        if not text:
            raise json.JSONDecodeError(f"Could not decode {len(raw)} bytes. First hex: {raw[:16].hex()}", "", 0)

        data  = json.loads(text)
        posts = data if isinstance(data, list) else data.get("posts", [])
        return domains_from_posts(posts), total, None

    except json.JSONDecodeError as e:
        return [], 0, f"json_error: {e}"
    except Exception as e:
        return [], 0, str(e)


def save_csv(domains: list) -> int:
    unique = sorted(set(d for d in domains if d))
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["#", "Domain", "Namecheap Check", "Wayback Machine", "Scraped At"])
        for i, d in enumerate(unique, 1):
            w.writerow([
                i, d,
                f"https://www.namecheap.com/domains/registration/results/?domain={d}",
                f"https://web.archive.org/web/*/{d}",
                ts,
            ])
    return len(unique)


def load_progress():
    if RESUME and os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE) as f:
                p = json.load(f)
            print(f"  [↺] Resuming from page {p['next_page']} "
                  f"({len(set(p['domains']))} domains so far)")
            return p["next_page"], p["domains"]
        except Exception:
            pass
    return 1, []


def save_progress(next_page, domains):
    with open(PROGRESS_FILE, "w") as f:
        json.dump({"next_page": next_page, "domains": list(set(domains))}, f)


def main():
    print("=" * 60)
    print("  FoodGawker Domain Scraper v4")
    print("=" * 60)
    print(f"  API      : {API_URL}")
    print(f"  Per page : {PER_PAGE} posts")
    print(f"  Pages    : {TOTAL_PAGES:,}  (~{TOTAL_PAGES*PER_PAGE:,} posts)")
    print(f"  Delay    : {DELAY}s")
    print(f"  Output   : {OUTPUT_FILE}")
    print("=" * 60)

    session = requests.Session()
    session.headers.update(HEADERS)

    # Warm up session — visit homepage first to get cookies
    print("\n  [*] Warming up session...")
    try:
        r = session.get("https://foodgawker.com/", timeout=20)
        print(f"  [✓] Homepage: {r.status_code} | Cookies: {dict(session.cookies)}")
    except Exception as e:
        print(f"  [!] Warmup failed: {e}")

    # Quick API test before full run
    print("  [*] Testing API...")
    try:
        r = session.get(API_URL, params={"page": 1, "per_page": 3, "sort": "latest"}, timeout=20)
        print(f"  [✓] API status: {r.status_code} | Length: {len(r.content)} bytes")
        print(f"  [✓] First 100 chars: {r.text[:100]}")
        if r.status_code == 200 and r.text.strip():
            data = r.json()
            posts = data if isinstance(data, list) else data.get("posts", [])
            print(f"  [✓] API working! Got {len(posts)} posts on test call.")
        else:
            print(f"  [!] Unexpected response. Check above.")
    except Exception as e:
        print(f"  [!] API test failed: {e}")

    start_page, all_domains = load_progress()
    actual_total = TOTAL_PAGES
    errors = 0

    print(f"\n  [*] Starting from page {start_page}...\n")

    for page in range(start_page, TOTAL_PAGES + 1):
        print(f"  Page {page:>6,}/{actual_total:,} ...", end=" ", flush=True)

        domains, total, err = fetch(session, page)

        if total and total != actual_total:
            actual_total = total
            print(f"\n  [✓] Total pages from API: {actual_total:,}")

        if err == "rate_limited":
            print("RATE LIMITED — sleeping 60s...")
            time.sleep(60)
            errors += 1
            continue
        elif err == "blocked_403":
            print("BLOCKED — sleeping 30s...")
            time.sleep(30)
            errors += 1
            continue
        elif err == "end_of_pages":
            print("END OF PAGES.")
            break
        elif err:
            print(f"ERROR: {err}")
            errors += 1
            if errors >= 10:
                print("  [!] 10 consecutive errors — stopping.")
                break
            time.sleep(5)
            continue

        errors = 0
        all_domains.extend(domains)
        print(f"{len(domains):>3} domains | total unique: {len(set(all_domains)):,}")

        if page % SAVE_EVERY == 0:
            save_progress(page + 1, all_domains)
            n = save_csv(all_domains)
            print(f"  [✓] Saved checkpoint — {n:,} unique domains\n")

        time.sleep(DELAY)

    total = save_csv(all_domains)
    if os.path.exists(PROGRESS_FILE):
        os.remove(PROGRESS_FILE)

    print()
    print("=" * 60)
    print(f"  DONE! {total:,} unique domains → {OUTPUT_FILE}")
    print("=" * 60)
    print("  Open the CSV → click Namecheap to check availability")
    print("               → click Wayback to verify food blog history")
    print("=" * 60)


if __name__ == "__main__":
    main()