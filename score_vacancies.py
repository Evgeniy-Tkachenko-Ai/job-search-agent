import anthropic
import csv
import html
import json
import os
import re
import sys
import time
from typing import Optional, Tuple

import requests

MODEL = "claude-haiku-4-5"

# Триггеры-конструкции, которыми работодатели просят отметить отклик
# кодовым словом/фразой (антиспам-фильтр). Ищем без учёта регистра.
_CODE_PHRASE_TRIGGERS = [
    r"начн(?:ите|и)\s+(?:свой\s+|ваш\s+)?отклик\w*\s+со?\s+слова",
    r"начн(?:ите|и)\s+(?:своё|свое|ваше)\s+сообщени\w*\s+со?\s+слова",
    r"начн(?:ите|и)\s+(?:своё|свое|ваше)\s+сопроводительн\w*\s+письм\w*\s+со?\s+слова",
    r"укажите\s+кодов(?:ое|ую)\s+(?:слово|фразу)",
    r"напиш(?:ите|и)\s+кодов(?:ое|ую)\s+(?:слово|фразу)",
    r"кодов(?:ое|ую)\s+(?:слово|фразу)\s+для\s+откли",
    r"напиш(?:ите|и)\s+в\s+сопроводительн\w*\s+письме",
    r"в\s+начале\s+(?:сопроводительного\s+письма|отклика|сообщения)\s+(?:напишите|укажите)",
]
_CODE_PHRASE_RE = re.compile("|".join(_CODE_PHRASE_TRIGGERS), re.IGNORECASE)
_QUOTED_RE = re.compile(r'[«"\'“]([^«»"\'”]{1,60})[»"\'”]')


def detect_code_phrase(text: str) -> Optional[str]:
    """Ищет в тексте вакансии инструкцию про кодовую фразу для отклика
    («начните отклик со слова...», «укажите кодовое слово...»,
    «напишите в сопроводительном письме...» и т.п.).

    Возвращает найденную фразу/слово, либо None, если ничего не найдено.
    """
    if not text:
        return None

    match = _CODE_PHRASE_RE.search(text)
    if not match:
        return None

    # Пытаемся найти конкретное слово/фразу в кавычках рядом с триггером.
    window = text[match.end():match.end() + 120]
    quoted = _QUOTED_RE.search(window)
    if quoted:
        return quoted.group(1).strip()

    # Иначе берём короткий хвост сразу после триггера до знака препинания.
    tail = re.match(r'[:\s]*([^.!?\n,;]{1,40})', window)
    if tail and tail.group(1).strip():
        return tail.group(1).strip()

    return match.group(0).strip()


_SALARY_NUM_RE = re.compile(r"\d[\d\s\xa0]*\d|\d")


def _salary_floor(salary: str) -> Optional[Tuple[int, str]]:
    """Извлекает нижнюю границу суммы и валюту из строки зарплаты.
    Возвращает None, если зарплата не указана или число не распозналось."""
    if not salary or not salary.strip():
        return None
    s = salary.replace("\xa0", " ")
    nums = [int(n.replace(" ", "").strip()) for n in _SALARY_NUM_RE.findall(s)]
    if not nums:
        return None
    currency = "USD" if ("$" in s or "usd" in s.lower() or "долл" in s.lower()) else "RUB"
    return min(nums), currency


def is_salary_too_low(salary: str) -> bool:
    """True, если зарплата УКАЗАНА и её нижняя граница ниже порога
    (80 000 ₽ или $1000). Если зарплата не указана — False (не исключаем)."""
    parsed = _salary_floor(salary)
    if parsed is None:
        return False
    floor, currency = parsed
    return floor < 1000 if currency == "USD" else floor < 80000


SYSTEM_PROMPT = """Ты — рекрутинговый ассистент. Оцениваешь вакансии для фрилансера/самозанятого.

Мой стек: n8n, REST API, webhooks, OAuth, LLM API (OpenAI/Claude), RAG, Telegram-боты, WhatsApp, Bitrix24, amoCRM, Claude Code, вайб-кодинг, автоматизация бизнес-процессов, интеграция ИИ.

Правила оценки:
1. score (1–10): релевантность стеку. Совпадение даже по 1–2 пунктам = минимум 6. Точное попадание = 8–10.
2. reason: одно предложение — почему такой балл.
3. code_phrase: если в описании явно указано начинать отклик с конкретного слова/фразы (например «Оркестратор», «ИИ») — извлеки. Иначе пустая строка.
4. salary_priority: «не указана» если поле пусто, «норм» если >= 80000 руб или >= $1000, «низкий» если ниже.
5. employment_ok: false ТОЛЬКО если явно требуется ТК РФ И обязательное физическое присутствие/резидентство в РФ. ГПХ, самозанятость, удалёнка без резидентства = true. Если не указано — true.

Отвечай ТОЛЬКО валидным JSON без markdown."""

SCHEMA = {
    "type": "object",
    "properties": {
        "score":           {"type": "integer"},
        "reason":          {"type": "string"},
        "code_phrase":     {"type": "string"},
        "salary_priority": {"type": "string"},
        "employment_ok":   {"type": "boolean"},
    },
    "required": ["score", "reason", "code_phrase", "salary_priority", "employment_ok"],
    "additionalProperties": False,
}

client = anthropic.Anthropic()


def score_vacancy(v: dict) -> dict:
    if is_salary_too_low(v.get("salary", "")):
        return {
            "score": 0,
            "причина": "Зарплата указана и ниже порога (80 000 ₽ / $1000) — исключено фильтром.",
            "кодовая_фраза": "",
            "приоритет_зарплаты": "низкий",
            "форма_оформления_ок": True,
            "исключено_по_зарплате": True,
        }
    text = (
        f"Название: {v['title']}\n"
        f"Зарплата: {v['salary'] or 'не указана'}\n"
        f"Город: {v['city'] or 'не указан'}"
    )
    resp = client.messages.create(
        model=MODEL,
        max_tokens=300,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": text}],
        output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
    )
    data = json.loads(next(b.text for b in resp.content if b.type == "text"))
    return {
        "score":               int(data["score"]),
        "причина":             data["reason"],
        "кодовая_фраза":       data.get("code_phrase", ""),
        "приоритет_зарплаты":  data["salary_priority"],
        "форма_оформления_ок": data["employment_ok"],
        "исключено_по_зарплате": False,
    }


def load_vacancies(path: str) -> list:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_csv(rows: list, path: str):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nСохранено {len(rows)} строк → {path}")


def _fmt_telegram_message(rows: list) -> str:
    """Формирует HTML-сообщение с топ-15 вакансий для Telegram."""
    lines = ["<b>🎯 Топ-15 вакансий по результатам скоринга</b>", ""]
    for i, r in enumerate(rows[:15], 1):
        title = html.escape(r["title"])
        link = r.get("link", "").strip()
        title_html = f'<a href="{html.escape(link)}">{title}</a>' if link else title
        salary = html.escape(r["salary"]) if r["salary"] else "зп не указана"
        city = html.escape(r["city"]) if r["city"] else "—"

        lines.append(f"<b>{i}. {r['score']}/10</b> — {title_html}")
        lines.append(f"💰 {salary}  |  📍 {city}")
        if not r.get("форма_оформления_ок", True):
            lines.append("⛔ требуется оформление по ТК РФ")
        phrase = r.get("кодовая_фраза", "").strip()
        if phrase:
            lines.append(f"🔑 <b>Кодовая фраза для отклика:</b> <code>{html.escape(phrase)}</code>")
        lines.append("")
    return "\n".join(lines)


def send_to_telegram(rows: list):
    """Отправляет топ-15 вакансий в Telegram. Токен и chat_id — из окружения."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print(
            "\n⚠️  TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID не заданы — "
            "пропускаю отправку в Telegram."
        )
        return

    text = _fmt_telegram_message(rows)
    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=30,
    )
    if resp.ok:
        print("\n✅ Топ-15 отправлены в Telegram.")
    else:
        print(f"\n❌ Ошибка отправки в Telegram: {resp.status_code} {resp.text}")


def main(limit: int = 20, output: str = "vacancies_scored.csv"):
    vacancies = load_vacancies("vacancies.csv")
    batch = vacancies[:limit]
    print(f"Обрабатываю {len(batch)} вакансий (model={MODEL})...\n")

    results = []
    errors = 0
    for i, v in enumerate(batch, 1):
        title_short = v["title"][:55]
        print(f"[{i:3d}/{len(batch)}] {title_short:<55}", end=" ", flush=True)
        full_text = " ".join(
            str(v.get(field, "")) for field in ("title", "description")
        )
        code_phrase = detect_code_phrase(full_text)
        try:
            scored = {**v, **score_vacancy(v), "code_phrase": code_phrase}
            results.append(scored)
            flag = "⛔" if not scored["форма_оформления_ок"] else ""
            print(f"→ {scored['score']:2d}/10  {scored['приоритет_зарплаты']}  {flag}")
        except Exception as e:
            errors += 1
            print(f"→ ERROR: {e}")
            results.append({
                **v,
                "score": 0, "причина": f"error: {e}",
                "кодовая_фраза": "", "приоритет_зарплаты": "?",
                "форма_оформления_ок": True,
                "исключено_по_зарплате": False,
                "code_phrase": code_phrase,
            })
        time.sleep(0.2)

    results.sort(key=lambda r: r["score"], reverse=True)
    top_pool = [r for r in results if not r.get("исключено_по_зарплате")]
    excluded = len(results) - len(top_pool)

    print("\n" + "=" * 72)
    print(f"ТОП-15 из {len(top_pool)} (ошибок: {errors}, исключено по зарплате: {excluded}):")
    print("=" * 72)
    for r in top_pool[:15]:
        ok = "" if r["форма_оформления_ок"] else "  ⛔ ТК РФ"
        kw = f"  🔑 «{r['кодовая_фраза']}»" if r["кодовая_фраза"] else ""
        print(f"  {r['score']:2d}/10  [{r['source']}]  {r['title'][:52]}")
        print(f"         {r['salary'] or '(зп не указана)'}  |  {r['city'] or '—'}{ok}{kw}")
        print(f"         {r['причина']}")
        print()

    save_csv(results, output)
    send_to_telegram(top_pool)


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    output = sys.argv[2] if len(sys.argv) > 2 else "vacancies_scored.csv"
    main(limit, output)
