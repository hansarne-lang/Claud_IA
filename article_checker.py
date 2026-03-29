#!/usr/bin/env python3
"""
Sjekker om det er kommet nye artikler på spillhistorie.no.
Lagrer siste kjente artikler i en JSON-fil og varsler om nye.

Bruk:
    python article_checker.py              # Sjekk én gang
    python article_checker.py --daemon 60  # Sjekk hvert 60. minutt
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import feedparser
import requests
from bs4 import BeautifulSoup

SITE_URL = "https://spillhistorie.no"
RSS_URLS = [
    f"{SITE_URL}/feed/",
    f"{SITE_URL}/feed/rss/",
    f"{SITE_URL}/rss/",
]
STATE_FILE = Path(__file__).parent / "seen_articles.json"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0"
    )
}


def load_seen_articles() -> set:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return set(data.get("urls", []))
        except (json.JSONDecodeError, KeyError):
            return set()
    return set()


def save_seen_articles(urls: set) -> None:
    STATE_FILE.write_text(
        json.dumps({"urls": sorted(urls), "updated": datetime.now().isoformat()},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def fetch_via_rss() -> list[dict]:
    """Henter artikler fra RSS-feed. Returnerer liste med dicts: {title, url, date}."""
    for rss_url in RSS_URLS:
        try:
            feed = feedparser.parse(rss_url)
            if feed.entries:
                articles = []
                for entry in feed.entries:
                    articles.append({
                        "title": entry.get("title", "Ukjent tittel"),
                        "url": entry.get("link", ""),
                        "date": entry.get("published", ""),
                    })
                print(f"  RSS OK: {rss_url} ({len(articles)} artikler)")
                return articles
        except Exception as e:
            print(f"  RSS feilet ({rss_url}): {e}")
    return []


def fetch_via_html() -> list[dict]:
    """Scraper forsiden for artikkellenker. Fallback hvis RSS ikke fungerer."""
    try:
        response = requests.get(SITE_URL, headers=HEADERS, timeout=15)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")

        articles = []

        # WordPress-typiske selektorer
        selectors = [
            "article h2 a",
            "article h1 a",
            ".post-title a",
            ".entry-title a",
            "h2.title a",
            ".jeg_post_title a",
        ]
        for selector in selectors:
            links = soup.select(selector)
            if links:
                for a in links:
                    href = a.get("href", "")
                    title = a.get_text(strip=True)
                    if href and title:
                        articles.append({"title": title, "url": href, "date": ""})
                break

        # Fallback: finn alle interne lenker som ligner artikkellenker
        if not articles:
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if SITE_URL in href and href != SITE_URL and href != SITE_URL + "/":
                    title = a.get_text(strip=True)
                    if len(title) > 10:
                        articles.append({"title": title, "url": href, "date": ""})

        # Fjern duplikater (samme URL)
        seen = set()
        unique = []
        for art in articles:
            if art["url"] not in seen:
                seen.add(art["url"])
                unique.append(art)

        print(f"  HTML-scraping OK: {len(unique)} artikler funnet")
        return unique

    except requests.RequestException as e:
        print(f"  HTML-scraping feilet: {e}")
        return []


def notify(articles: list[dict]) -> None:
    """Viser varsler i terminalen. Prøver også desktop-varsler på Linux/Mac."""
    print("\n" + "=" * 60)
    print(f"  NYE ARTIKLER FUNNET: {len(articles)} stk")
    print("=" * 60)
    for art in articles:
        print(f"\n  Tittel: {art['title']}")
        print(f"  URL:    {art['url']}")
        if art.get("date"):
            print(f"  Dato:   {art['date']}")

    # Desktop-varsel (valgfritt – krever notify-send på Linux eller osascript på Mac)
    summary = f"spillhistorie.no: {len(articles)} ny(e) artikkel(er)"
    body = "\n".join(a["title"] for a in articles[:3])
    if len(articles) > 3:
        body += f"\n...og {len(articles) - 3} til"

    try:
        if sys.platform == "linux":
            os.system(f'notify-send "{summary}" "{body}"')
        elif sys.platform == "darwin":
            os.system(
                f'osascript -e \'display notification "{body}" with title "{summary}"\''
            )
    except Exception:
        pass  # Desktop-varsel er valgfritt


def check_once() -> list[dict]:
    """Utfører én sjekk og returnerer eventuelle nye artikler."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n[{now}] Sjekker spillhistorie.no ...")

    # Prøv RSS først, deretter HTML-scraping
    articles = fetch_via_rss()
    if not articles:
        print("  RSS ikke tilgjengelig, prøver HTML-scraping ...")
        articles = fetch_via_html()

    if not articles:
        print("  Kunne ikke hente artikler. Sjekk internettforbindelsen.")
        return []

    seen = load_seen_articles()
    new_articles = [a for a in articles if a["url"] not in seen]

    if new_articles:
        notify(new_articles)
        seen.update(a["url"] for a in articles)
        save_seen_articles(seen)
    else:
        print(f"  Ingen nye artikler. ({len(articles)} kjente artikler)")
        # Oppdater likevel i tilfelle første kjøring
        if not seen:
            save_seen_articles({a["url"] for a in articles})
            print(f"  Lagret {len(articles)} artikler som utgangspunkt.")

    return new_articles


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sjekker spillhistorie.no for nye artikler."
    )
    parser.add_argument(
        "--daemon",
        type=int,
        metavar="MINUTTER",
        help="Kjør kontinuerlig og sjekk hvert N. minutt (f.eks. --daemon 60)",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Slett lagret tilstand og start på nytt",
    )
    args = parser.parse_args()

    if args.reset:
        if STATE_FILE.exists():
            STATE_FILE.unlink()
            print("Tilstand slettet. Alle artikler vil bli sett på som nye ved neste kjøring.")
        else:
            print("Ingen lagret tilstand å slette.")
        return

    if args.daemon:
        interval = args.daemon * 60
        print(f"Kjører i daemon-modus, sjekker hvert {args.daemon}. minutt.")
        print("Trykk Ctrl+C for å stoppe.\n")
        while True:
            check_once()
            time.sleep(interval)
    else:
        check_once()


if __name__ == "__main__":
    main()
