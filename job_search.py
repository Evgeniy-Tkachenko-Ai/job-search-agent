import requests
from bs4 import BeautifulSoup
import csv
import re
import time
import sys
from collections import Counter

KEYWORDS = [
    "n8n",
    "AI-автоматизация",
    "AI-агент",
    "ИИ-интегратор",
    "automation specialist",
    "RAG",
    "Bitrix24",
    "amoCRM",
    "vibe coding",
    "Claude",
    "ChatGPT",
    "Antigravity",
]

# Публикация не старше N дней (параметр hh.ru "period")
SEARCH_PERIOD_DAYS = 15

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
HABR_BASE = "https://career.habr.com"


# ── hh.ru ──────────────────────────────────────────────────────────────────

def _hh_salary(card) -> str:
    comp_labels = card.select_one('[class*="compensation-labels"]')
    if comp_labels:
        prev = comp_labels.find_previous_sibling("span")
        if prev:
            return prev.get_text(separator=" ", strip=True)
    return ""


def parse_hh(keyword: str, domain: str = "hh.ru", pages: int = 5) -> list[dict]:
    results = []
    for page in range(pages):
        params = {
            "text": keyword,
            "page": page,
            "per_page": 20,
            "search_field": "name",
            "period": SEARCH_PERIOD_DAYS,
        }
        resp = requests.get(
            f"https://{domain}/search/vacancy", params=params, headers=HEADERS, timeout=15
        )
        if resp.status_code != 200:
            print(f"  [{domain}] page {page}: HTTP {resp.status_code}", file=sys.stderr)
            break
        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select("div[data-qa='vacancy-serp__vacancy']")
        if not cards:
            break
        for card in cards:
            title_tag = card.select_one("a[data-qa='serp-item__title']")
            if not title_tag:
                continue
            href = title_tag.get("href", "").split("?")[0]  # strip UTM
            link = f"https://{domain}{href}" if href.startswith("/") else href
            city_tag = card.select_one("[data-qa='vacancy-serp__vacancy-address']")
            results.append({
                "source": domain,
                "keyword": keyword,
                "title": title_tag.get_text(strip=True),
                "link": link,
                "salary": _hh_salary(card),
                "city": city_tag.get_text(strip=True) if city_tag else "",
            })
        print(f"  [{domain}] {keyword!r} page {page}: {len(cards)} vacancies")
        time.sleep(1.5)
    return results


# ── habr.career ────────────────────────────────────────────────────────────

def _habr_salary(card) -> str:
    tag = card.select_one(".vacancy-card__salary")
    if not tag:
        return ""
    text = tag.get_text(separator=" ", strip=True)
    # "Зарплата не указана ..." means no explicit salary
    return "" if text.startswith("Зарплата не указана") else text


def _habr_city(card) -> str:
    # SVG icon hierarchy: svg → div.chip-with-icon__icon → div.basic-chip
    # Sibling of chip-with-icon__icon is chip-with-icon__text
    cities = []
    for icon in card.select("svg.svg-icon--icon-placemark"):
        icon_div = icon.parent          # div.chip-with-icon__icon
        chip_div = icon_div.parent      # div.basic-chip
        text_div = chip_div.select_one(".chip-with-icon__text")
        if text_div:
            cities.append(text_div.get_text(strip=True))
    return ", ".join(cities)


def parse_habr(keyword: str, pages: int = 5) -> list[dict]:
    results = []
    for page in range(1, pages + 1):
        params = {"q": keyword, "page": page}
        resp = requests.get(
            f"{HABR_BASE}/vacancies", params=params, headers=HEADERS, timeout=15
        )
        if resp.status_code != 200:
            print(f"  [habr] page {page}: HTTP {resp.status_code}", file=sys.stderr)
            break
        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select(".vacancy-card")
        if not cards:
            break
        for card in cards:
            title_tag = card.select_one(".vacancy-card__title-link")
            if not title_tag:
                continue
            href = title_tag.get("href", "")
            link = f"{HABR_BASE}{href}" if href.startswith("/") else href
            results.append({
                "source": "habr.career",
                "keyword": keyword,
                "title": title_tag.get_text(strip=True),
                "link": link,
                "salary": _habr_salary(card),
                "city": _habr_city(card),
            })
        print(f"  [habr] {keyword!r} page {page}: {len(cards)} vacancies")
        time.sleep(1.5)
    return results


# ── combined ───────────────────────────────────────────────────────────────

_VACANCY_ID_RE = re.compile(r"/vacancy/(\d+)")


def vacancy_key(row: dict) -> str:
    """Ключ для дедупа. HH-вакансии схлопываются по числовому ID
    (один и тот же /vacancy/<ID> на hh.ru / hh.kz / rabota.by /
    headhunter.ge — это одна вакансия). Остальное (например habr,
    у которого ссылки вида /vacancies/<ID>) — по полной ссылке."""
    m = _VACANCY_ID_RE.search(row["link"])
    return f"id:{m.group(1)}" if m else f"link:{row['link']}"


def _domain_rank(source: str) -> int:
    """Приоритет источника при дедупе: чем меньше, тем важнее (hh.ru — 0)."""
    try:
        return HH_DOMAINS.index(source)
    except ValueError:
        return len(HH_DOMAINS)  # не-HH источники (habr) — низший приоритет


def dedupe(rows: list[dict]) -> list[dict]:
    best: dict[str, dict] = {}
    order: list[str] = []
    for r in rows:
        key = vacancy_key(r)
        if key not in best:
            best[key] = r
            order.append(key)
        elif _domain_rank(r["source"]) < _domain_rank(best[key]["source"]):
            best[key] = r  # та же вакансия с более приоритетного домена (hh.ru)
    return [best[k] for k in order]


def matches_region(row: dict) -> bool:
    """Регион поиска: удалённые вакансии без привязки к городу
    + вакансии с упоминанием Батуми/Грузии (в городе или названии)."""
    city = (row.get("city") or "").strip()
    haystack = f"{row.get('title', '')} {city}".lower()
    if not city:
        return True
    if "удал" in haystack or "батуми" in haystack or "груз" in haystack:
        return True
    return False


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
    all_vacancies: list[dict] = []

    for kw in KEYWORDS:
        print(f"\nKeyword: {kw!r}")
        for domain in HH_DOMAINS:
            all_vacancies.extend(parse_hh(kw, domain))
        all_vacancies.extend(parse_habr(kw))

    before = len(all_vacancies)
    all_vacancies = dedupe(all_vacancies)
    dupes = before - len(all_vacancies)

    before_region = len(all_vacancies)
    all_vacancies = [v for v in all_vacancies if matches_region(v)]
    out_of_region = before_region - len(all_vacancies)

    print(f"\n{'='*55}")
    print(f"Total collected   : {before}")
    print(f"Duplicates removed: {dupes}")
    print(f"Out of region     : {out_of_region}")
    print(f"Unique vacancies  : {len(all_vacancies)}")
    print("=" * 55)

    counts = Counter(v["source"] for v in all_vacancies)
    print("Vacancies per source:")
    for source in [*HH_DOMAINS, "habr.career"]:
        print(f"  {source:<15} {counts.get(source, 0)}")
    print("=" * 55)

    for v in all_vacancies:
        print(f"\n[{v['source']}] [{v['keyword']}]")
        print(f"  {v['title']}")
        print(f"  {v['link']}")
        print(f"  Salary: {v['salary'] or '—'}  |  City: {v['city'] or '—'}")

    save_csv(all_vacancies, "vacancies.csv")
