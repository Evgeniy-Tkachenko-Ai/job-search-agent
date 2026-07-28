import requests
from bs4 import BeautifulSoup
import csv
import time
import sys
from collections import Counter

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9",
}

# HH-family domains: same page structure, only the domain differs.
HH_DOMAINS = ["hh.ru", "hh.kz", "rabota.by", "headhunter.ge"]


def _extract_salary(card: BeautifulSoup) -> str:
    # Salary span is the previous sibling of the compensation-labels div
    comp_labels = card.select_one('[class*="compensation-labels"]')
    if comp_labels:
        prev = comp_labels.find_previous_sibling("span")
        if prev:
            return prev.get_text(separator=" ", strip=True)
    return ""


def parse_hh(keyword: str, domain: str = "hh.ru", pages: int = 3) -> list[dict]:
    results = []
    url = f"https://{domain}/search/vacancy"
    for page in range(pages):
        params = {
            "text": keyword,
            "page": page,
            "per_page": 20,
            "search_field": "name",
        }
        resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"[{domain}] page {page}: HTTP {resp.status_code}", file=sys.stderr)
            break

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select("div[data-qa='vacancy-serp__vacancy']")
        if not cards:
            print(f"[{domain}] page {page}: no cards found, stopping", file=sys.stderr)
            break

        for card in cards:
            title_tag = card.select_one("a[data-qa='serp-item__title']")
            if not title_tag:
                continue
            title = title_tag.get_text(strip=True)
            href = title_tag.get("href", "").split("?")[0]  # strip UTM
            link = f"https://{domain}{href}" if href.startswith("/") else href

            salary = _extract_salary(card)
            city_tag = card.select_one("[data-qa='vacancy-serp__vacancy-address']")
            city = city_tag.get_text(strip=True) if city_tag else ""

            results.append({
                "source": domain,
                "keyword": keyword,
                "title": title,
                "link": link,
                "salary": salary,
                "city": city,
            })

        print(f"[{domain}] page {page}: {len(cards)} vacancies")
        time.sleep(1.5)

    return results


def fetch_description(link: str) -> str:
    """Загружает страницу вакансии и достаёт из неё полное текстовое описание
    (data-qa="vacancy-description" — стабильный атрибут разметки hh.ru)."""
    try:
        resp = requests.get(link, headers=HEADERS, timeout=15)
    except requests.RequestException as e:
        print(f"  description fetch error for {link}: {e}", file=sys.stderr)
        return ""

    if resp.status_code != 200:
        print(f"  description fetch failed for {link}: HTTP {resp.status_code}", file=sys.stderr)
        return ""

    soup = BeautifulSoup(resp.text, "html.parser")
    desc_tag = soup.select_one('[data-qa="vacancy-description"]')
    return desc_tag.get_text(separator=" ", strip=True) if desc_tag else ""


def enrich_with_descriptions(rows: list[dict], delay: float = 1.5) -> list[dict]:
    """Добавляет поле description в каждую вакансию, заходя на её страницу.
    delay — пауза между запросами страниц вакансий, чтобы не словить бан."""
    for i, row in enumerate(rows, 1):
        row["description"] = fetch_description(row["link"])
        print(f"  [{i}/{len(rows)}] description: {len(row['description']):4d} chars — {row['title'][:50]}")
        time.sleep(delay)
    return rows


def dedupe(rows: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out = []
    for r in rows:
        if r["link"] not in seen:
            seen.add(r["link"])
            out.append(r)
    return out


def save_csv(rows: list[dict], path: str):
    if not rows:
        print("No results to save.")
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved {len(rows)} rows → {path}")


if __name__ == "__main__":
    keyword = "n8n"

    vacancies: list[dict] = []
    for domain in HH_DOMAINS:
        print(f"Searching {domain} for: {keyword!r}")
        vacancies.extend(parse_hh(keyword, domain, pages=3))

    before = len(vacancies)
    vacancies = dedupe(vacancies)
    print(f"\nTotal found: {before}  |  unique after dedup: {len(vacancies)}\n")

    print("Fetching full descriptions...")
    vacancies = enrich_with_descriptions(vacancies)
    print()

    for v in vacancies:
        print(f"  [{v['source']}] {v['title']}")
        print(f"    {v['link']}")
        print(f"    Salary: {v['salary'] or '—'}  |  City: {v['city'] or '—'}")
        print()

    counts = Counter(v["source"] for v in vacancies)
    print("Vacancies per domain:")
    for domain in HH_DOMAINS:
        print(f"  {domain:<15} {counts.get(domain, 0)}")

    save_csv(vacancies, "vacancies_hh.csv")
