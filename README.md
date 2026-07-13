# job-search-agent

Автоматический агент для ежедневного поиска вакансий с AI-скорингом и доставкой топ-15 в Telegram.

---

## Проблема

Ручной поиск на hh.ru и Хабр — это 30–40 минут в день: зашёл, отфильтровал, прочитал, оценил. Большинство вакансий нерелевантны, но их всё равно приходится просматривать. Если не проверять каждый день — пропускаешь свежие отклики в первые часы, когда конкуренция минимальна.

## Решение

Скрипт запускается автоматически каждое утро через launchd (macOS). Парсит hh.ru + Хабр по ключевым словам, скорит каждую вакансию через Claude API и присылает топ-15 прямо в Telegram — можно просмотреть за 2 минуты с телефона.

---

## Как работает

```
launchd (09:00)
    └── run_daily.sh
          ├── job_search.py       → парсинг hh.ru / Хабр → vacancies.csv
          └── score_vacancies.py  → скоринг через Claude → топ-15 → Telegram
```

### Парсинг (`job_search.py`)

- Обходит **4 домена HH-семейства** (hh.ru, hh.kz, rabota.by, headhunter.ge) и **Хабр.Карьеру** по 5 ключевым словам (n8n, автоматизация, ИИ-интегратор, и др.)
- Дедупликация по числовому ID вакансии: одна и та же позиция на hh.ru и hh.kz считается одной записью, остаётся вариант с более приоритетного домена
- Результат — `vacancies.csv` (~200–400 строк за прогон)

### Скоринг (`score_vacancies.py`)

- Для каждой вакансии вызывает **Claude Haiku** через structured output (JSON Schema)
- Модель возвращает: `score` (1–10), причину, кодовую фразу для отклика, приоритет зарплаты, флаг обязательного ТК РФ
- Результаты сортируются по score, топ-15 форматируются в HTML и отправляются в Telegram

### Автозапуск

macOS LaunchAgent запускает `run_daily.sh` каждое утро. Скрипт читает API-ключи из `~/.zshrc`, не требует открытого терминала.

---

## Стек

| Компонент | Инструмент |
|-----------|-----------|
| Язык | Python 3 (stdlib + requests + beautifulsoup4) |
| AI-скоринг | Claude Haiku (Anthropic API, structured output) |
| Источники вакансий | HTML-парсинг hh.ru и Хабр.Карьера (requests + BeautifulSoup) |
| Доставка | Telegram Bot API |
| Автозапуск (macOS) | launchd / LaunchAgent |

---

## Как запустить

### 1. Зависимости

```bash
pip install anthropic requests beautifulsoup4
```

### 2. Переменные окружения

Скопируй `.env.example` и заполни:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export TELEGRAM_BOT_TOKEN=123456789:AAF...
export TELEGRAM_CHAT_ID=123456789   # твой chat_id, узнать через @userinfobot
```

Добавь в `~/.zshrc` (или другой профиль) — `run_daily.sh` подхватывает их оттуда.

### 3. Запуск вручную

```bash
# Парсинг (результат → vacancies.csv)
python3 job_search.py

# Скоринг топ-250 + отправка в Telegram
python3 score_vacancies.py 250
```

### 4. Автозапуск через launchd (macOS)

Создай файл `~/Library/LaunchAgents/com.jobagent.daily.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.jobagent.daily</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/zsh</string>
        <string>/path/to/job-agent/run_daily.sh</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>9</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>
    <key>RunAtLoad</key>
    <false/>
</dict>
</plist>
```

```bash
launchctl load ~/Library/LaunchAgents/com.jobagent.daily.plist
```

---

## Пример вывода в Telegram

```
🎯 Топ-15 вакансий по результатам скоринга

1. 9/10 — Интегратор n8n + AI (фриланс, удалёнка)
💰 от 150 000 ₽  |  📍 Москва (удалённо)
🔑 Кодовая фраза для отклика: Оркестратор

2. 8/10 — Python-разработчик, автоматизация процессов
💰 от 120 000 ₽  |  📍 Не указан
...
```
