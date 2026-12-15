# Публикация основного NEXORA и Pay на Vercel

Статус: основной бот и Pay **переведены на webhook и работают** на
`https://nexora-main-pay.vercel.app`. Старые polling-процессы (`bot.py`,
`pay_bot.py`) должны быть остановлены: Telegram не отдаёт обновления через
polling, пока у бота установлен webhook.

## Что сделано в коде

- `api/telegram.py` — webhook для основного бота, настроенных зеркал и Pay.
  Заголовок `X-Telegram-Bot-Api-Secret-Token` обязателен (`MAIN_WEBHOOK_SECRET`
  / `PAY_WEBHOOK_SECRET`).
- `api/index.py` — единая точка входа Vercel: направляет запрос в webhook или в
  cron-обработчик (в том числе по заголовку `x-vercel-cron`).
- `api/cron.py` — защищённые задания: `auto` (по умолчанию), `init`, `db`,
  `db_after_runtime`, `env`, `ping`, `status`, `selftest`, `webhooks`.
  Доступ — `Authorization: Bearer <CRON_SECRET>` (так ходит Vercel Cron) либо
  временный `SETUP_TOKEN` в параметре `token`.
- `pyproject.toml` — Vercel устанавливает зависимости именно из него, поэтому
  `[project].dependencies` обязателен; `requirements.txt` оставлен для локальной
  установки. `.python-version` фиксирует Python 3.12.
- `vercel.json` — `maxDuration` для функции и ежедневный cron (`0 3 * * *`).
  На тарифе Hobby расписание может запускаться не чаще одного раза в сутки.
- `database/pg_compat.py` — адаптер PostgreSQL под SQLite-подобный код:
  `executemany`, `cursor()`, и `search_path` переустанавливается при каждом
  взятии соединения из пула, чтобы сессия не наследовала чужую схему.

## База данных

- Одна PostgreSQL-база, две схемы: `nexora` (56 таблиц — пользователи,
  экономика, контент) и `nexora_pay` (12 таблиц — платежи, Crypto Pay,
  приложения). Схемы создаются автоматически.
- Данные из старых SQLite-файлов не переносились: база начата с нуля.
- Медиа (фото и видео) остаются в Telegram, в базе хранятся только `file_id`.

## Переменные окружения проекта

`NEXORA_DATABASE_URL`, `BOT_TOKEN`, `PAY_BOT_TOKEN`, `ADMIN_IDS`,
`MAIN_WEBHOOK_SECRET`, `PAY_WEBHOOK_SECRET`, `CRON_SECRET` — обязательные.
`CRYPTO_PAY_TOKEN` — по желанию, и сама переменная не включает оплату: способ
включается в настройках бота.

Значения задаются только в Vercel (Settings → Environment Variables) для
Production и Preview. В репозиторий и в чат они не попадают.

## Как проверить после изменений

1. Открыть `https://<домен>/api/telegram` — должен вернуться
   `{"ok": true, "service": "NEXORA Telegram webhook"}` без экрана входа Vercel.
   Deployment Protection в режиме **Standard Protection** production-домен не
   закрывает, поэтому менять её не нужно.
2. `GET /api/cron?job=status&token=<SETUP_TOKEN>` — покажет схему, число таблиц,
   число пользователей и состояние webhook обоих ботов.
3. Написать `/start` основному боту и Pay: число пользователей должно вырасти,
   а `pending_update_count` в `status` — остаться 0.

## Ограничения, о которых нужно помнить

- Vercel не держит постоянный процесс: динамические партнёрские зеркала с
  polling (`services/partner_runner.py`) в этой схеме не работают, их токены
  по-прежнему хранятся в базе открытым текстом.
- Фоновые задачи (автопостинг, проверка Crypto Pay, повторы выдачи) выполняются
  только при запуске cron: на Hobby — раз в сутки, задержка возможна.
- Возврат к старому серверу: `GET /api/cron?job=webhooks&mode=delete&token=<…>`
  снимает webhook, после чего старый polling-процесс снова получит обновления.
