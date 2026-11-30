# Мониторинг прода: watchdog `.github/workflows/healthcheck.yml`

## Зачем

Деплой-гейт (`deploy.yml`) ловит только момент рестарта: он ждёт `/healthz`,
`/readyz` и `verify_polling.py` в течение 60 секунд и падает, если бот не поднялся.
Прогон 2026-11-21 был зелёным, а позже бот умер молча: polling остановился,
HTTP-сервер продолжал отвечать 200, деплой об этом никогда не узнал.

`healthcheck.yml` — независимая проверка снаружи, раз в 20 минут по cron и вручную
(`workflow_dispatch`). Если любой RUNNING-чек провалился, прогон краснеет, и GitHub
присылает владельцу письмо о failed scheduled run. Это и есть уведомление — отдельного
канала (бот, вебхук) нет, чтобы watchdog не зависел от того же процесса, который он
сторожит.

## Что проверяет

По SSH на прод (`ALTARE_HOST`/`ALTARE_PORT`/`ALTARE_USER`, ключ `ALTARE_SSH_KEY`,
`SSH_KNOWN_HOSTS` если задан, иначе `ssh-keyscan`), таймаут 15 с, две попытки на
транспортные ошибки:

| Проверка | Провал = |
|---|---|
| `supervisorctl status bytebot-bot bytebot-worker` — оба `RUNNING` | процесс упал или не стартовал |
| `curl -fsS localhost:8080/healthz` (3 попытки по 5 с) | HTTP-сервер бота не отвечает |
| `curl -fsS localhost:8080/readyz` (3 попытки по 5 с) | нет БД или Redis |
| `systemctl is-enabled supervisor` | **не** провал: печатается `::warning::`, если не `enabled` — после ребута хоста бот сам не поднимется |
| `git rev-parse --short HEAD` в `/opt/bytebot` | **не** провал: печатается, какой коммит реально крутится |

Любой из первых трёх провалов → `::error::` с понятным текстом и exit 1. Токены и
секреты не печатаются никогда.

## Почему НЕЛЬЗЯ пробинг через Telegram `getUpdates`

Не добавляй сюда (и никуда ещё) проверку «жив ли бот» через `getUpdates` с `BOT_TOKEN`.
Telegram держит один long-poll на бота: вызов `getUpdates` из watchdog забирает
очередь обновлений, а Telegram завершает старый poll у живого бота
(`409 Conflict: terminated by other getUpdates request`). Результат: watchdog
«проверкой» сам убивает polling и теряет апдейты пользователей — ложное срабатывание
превращается в реальный инцидент.

Что использовать вместо этого:

- HTTP `/healthz` + `/readyz` — если вызов сделан без токена, он не трогает Telegram;
- проверка живого polling по логу: `scripts/deploy/verify_polling.py` (в деплое) —
  он читает строки `Run polling for bot @` и `getWebhookInfo`, но не вызывает `getUpdates`;
- `supervisorctl status` — процесс жив и не перезапускается;
- ручной `getWebhookInfo` от владельца (`pending_update_count` растёт при мёртвом
  polling) — одиночный вызов, поток апдейтов не перехватывает.

## Как читать failed run

```bash
gh run list --workflow healthcheck --limit 10
gh run view <run-id> --log-failed        # только упавший шаг
gh run view <run-id> --log              # весь лог
gh run rerun <run-id>                    # после починки
```

В логе шаг `Liveness probe over SSH (retry 2)` печатает вывод `supervisorctl status`,
результат каждой пробы и `prod HEAD`. Читать сверху вниз:

- `bytebot-bot is not RUNNING` / `bytebot-worker is not RUNNING` — смотри
  `/var/log/bytebot-bot.log`, обычно `TelegramConflictError` (второй polling),
  `Unauthorized` (битый токен) или OOM;
- `healthz failed` — процесс лежит или не слушает `8080`;
- `readyz failed` — БД/Redis недоступны, `podman`/`postgres`/`redis` на хосте;
- `SSH to Altare failed after 2 attempts` — хост выключен или остановлен на Altare,
  действуй по `docs/RUN.md §10 Runbook`;
- `::warning::` про `is-enabled` или `git HEAD` — прогон зелёный, но есть риск
  (бот не поднимется после ребута / прод не на том коммите).

Если прогон упал, а бот при этом отвечает: сначала повтори прогон; проба сделана с
тремя попытками и повторами, так что «моргнуло» уже маловероятно.

## Ручной аналог

То же самое без GitHub Actions:

```bash
ssh -p "$ALTARE_PORT" "$ALTARE_USER"@"$ALTARE_HOST" \
  'sudo supervisorctl status bytebot-bot bytebot-worker; \
   curl -fsS localhost:8080/healthz && echo; \
   curl -fsS localhost:8080/readyz && echo; \
   systemctl is-enabled supervisor; \
   cd /opt/bytebot && git rev-parse --short HEAD'
```

Ручной запуск workflow: `gh workflow run healthcheck.yml`, затем `gh run watch`.
Если прод намеренно остановлен (переезд, обслуживание), отключи watchdog:
`gh workflow disable healthcheck.yml`, после — `gh workflow enable healthcheck.yml`.

## Деплой-гейт и watchdog — разные роли

| | `deploy.yml` | `healthcheck.yml` |
|---|---|---|
| Когда | после успешного CI на `main` | каждые 20 минут |
| Что | быстрый старт-чек: пробы 60 с после рестарта | защита от молчаливой смерти между деплоями |
| Падение | деплой краснеет, изменения уже на хосте | письмо владельцу, код не меняется |

Одно не заменяет другое: зелёный деплой означает «поднялось», а не «работает до
следующего деплоя». Cron запускается только с дефолтной ветки, GitHub может
задержать старт на несколько минут, и пропущенные окна — норма; важна не точность
до секунды, а то, что смерть бота обнаруживается в пределах получаса.

Зависимости от новой инфраструктуры нет: workflow использует те же секреты, что и
деплой, и не требует установки чего-либо на прод.
