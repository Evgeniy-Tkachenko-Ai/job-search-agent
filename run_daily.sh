#!/bin/zsh
# ─────────────────────────────────────────────────────────────────────────
#  job-agent — ежедневный прогон: парсинг → скоринг → топ-15 в Telegram.
#  Запускается через launchd (LaunchAgent). Работает без открытого
#  терминала, пока пользователь залогинен в macOS.
# ─────────────────────────────────────────────────────────────────────────
set -u

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON="/usr/bin/python3"
SCORE_LIMIT=250          # сколько вакансий скорить (топ-15 берётся из них)
LOG="$PROJECT_DIR/run_daily.log"

# Берём ТОЛЬКО нужные переменные из ~/.zshrc — единый источник правды.
# grep вытаскивает строки вида `export VAR=...`, eval экспортирует их сюда.
eval "$(grep -E '^[[:space:]]*export (ANTHROPIC_API_KEY|TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID)=' "$HOME/.zshrc")"

cd "$PROJECT_DIR" || exit 1

{
  echo "═══════════════════════════════════════════════"
  echo "▶ $(date '+%Y-%m-%d %H:%M:%S')  старт ежедневного прогона"

  # Проверяем, что ключи подхватились (значения не печатаем).
  for v in ANTHROPIC_API_KEY TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID; do
    if [[ -z "${(P)v:-}" ]]; then
      echo "✖ переменная $v не найдена в ~/.zshrc — прерываю"
      exit 1
    fi
  done

  echo "① Парсинг вакансий…"
  "$PYTHON" job_search.py || { echo "✖ парсинг завершился с ошибкой"; exit 1; }

  echo "② Скоринг + отправка топ-15 в Telegram…"
  "$PYTHON" score_vacancies.py "$SCORE_LIMIT" || { echo "✖ скоринг завершился с ошибкой"; exit 1; }

  echo "✔ $(date '+%Y-%m-%d %H:%M:%S')  готово"
} >> "$LOG" 2>&1
