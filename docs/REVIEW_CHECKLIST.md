# Чек-лист по первому ревью (18 пунктов)

Статусы обновлены по итогам второго захода (коммиты ниже).

| # | Пункт | Статус | Коммит/PR | Комментарий |
|---|-------|--------|-----------|-------------|
| 1 | Секреты в коде | частично | `faa428a` (PR #1) | В коде/HEAD чисто: `.env` + `.env.example`, токен/пароль из окружения. История git **не очищена** — секрет остался в коммите `2e547ba` (см. ниже). Ротация — за владельцем. |
| 2 | Эскроу sell не списывается, баланс на float, гонки | сделано | `faa428a`, `11a61a5`, `14b885b` | Атомарный условный UPDATE на Decimal в одной транзакции с созданием, проверка остатка, нет `scalar_one()`. Ledger (`ledger_transactions`) пишется в той же транзакции (`14b885b`). |
| 3 | Не запускается из свежего клона | сделано | `faa428a` | `requirements.txt`, `scripts/init_db.py`, README, docker-compose. `localhost`-дефолтов больше нет: `DATABASE_URL` или все `POSTGRES_*` обязательны (`require_database_url()`, `14b885b`). |
| 4 | Новый engine на каждый запрос | сделано | `faa428a` | Singleton engine/sessionmaker, dispose при shutdown. |
| 5 | `scalar_one()`/отсутствующие строки роняют хендлеры | сделано | `faa428a`, `11a61a5` | `None`-семантика в DB-слое + гарды в хендлерах, включая sell-флоу без строки P2P-рынка. |
| 6 | IDOR `select_offer` без владельца | сделано | `11a61a5` | Owner-scoped во всех `edit_*` и `offers`. Остаток аудита: авторизация прочих callback с id (payment toggle/delete/title) — второй заход, аудит денежного потока. |
| 7 | Баны никогда не истекают; middleware только на callback | сделано | `11a61a5` | Ленивое истечение `expiry <= today`, middleware на сообщения, `user is None` guard. |
| 8 | Лимиты: смешаны limit_buy/limit_sell, sell не проверяется | сделано* | `11a61a5` | Семантика определена: per-side максимумы, строка опциональна. *Требует пересмотра seed-значений при деплое. |
| 9 | `filter_decimal` → UnboundLocalError | сделано | `faa428a` | Бросает внятный `ValueError`, вызывающие ловят и делают fallback. |
| 10 | Обновление курсов хрупкое | частично | `11a61a5` | Таймауты, логирование, цикл не умирает при сбое. Осталось: последовательные запросы вместо параллельных, Binance `/api/v1` → `/api/v3`. |
| 11 | Индексы tuple (`user[8]`, `offer[10]`…) в ~268 местах | сделано | `14b885b` | Все выборки DB-слоя возвращают NamedTuple (UserInfo/OfferInfo/PaymentInfo/BanInfo/P2pMarketInfo/UserPaymentInfo/AmountCryptoInfo); 361 доступ в `src/` переведён на атрибуты. Остались только `i[0]` — распаковка Row→entity в клавиатурах. |
| 12 | Нет constraints; payment_method CSV | сделано | `faa428a`, `14b885b`, `0fba6e3` | `nullable=False` + UNIQUE через Alembic 0001 с дедупликацией на существующей БД; payment ids хранятся JSON, непустой выбор и ownership проверяются в DB-слое и callback'ах. (`payment_data` — одиночный текст реквизитов, таблицей не требуется.) |
| 13 | NaN/Inf проходят валидацию | сделано | `11a61a5` | Хелперы `parse_finite_positive_float`/`parse_limit_range` + DB-валидация. |
| 14 | FSM в памяти, `skip_updates=False` | частично | `11a61a5`, `14b885b` | `skip_updates=True` и идемпотентность создания (ключ в FSM + ledger) сделаны. MemoryStorage — дефолт без REDIS_URL; с REDIS_URL включается RedisStorage (aiogram 3). |
| 15 | Мёртвые заглушки и `print(1)`/`skip_updates` | сделано | `11a61a5` | Все три `pass`-заглушки удалены, `LoggerFactory` исправлен. |
| 16 | `except: pass`/`print` вместо логирования | сделано | `11a61a5` | Глобальный errors_handler + logging по коду. Остался один осознанный `pass` на `CancelledError` при shutdown. |
| 17 | Нет тестов и CI | сделано | `11a61a5`, `14b885b`, `0fba6e3` | 73 теста (unittest+pytest, включая миграции на копии БД с дублями); GitHub Actions: pytest + ruff + black на каждый push/PR. |
| 18 | Нет README/requirements/.gitignore; data_processing; монолиты; aiogram 2 | частично | `faa428a`, CI-коммит | Документация/.gitignore есть; line endings нормализованы (black + `.gitattributes` `eol=lf`). Удаление `data_processing.py` и разбиение `create_advertisement.py` выполнены (рефакторинг-серия после PR #14); разбиение `inline_keyboards.py` на тематические модули выполнено (шим с реэкспортом, PR #16). Миграция на aiogram 3 сделана (Router/FSMContext/middleware v3, PR #6); поднятие до aiogram 3.34 требует Python 3.12+. |

## Секреты и история git (п.1)

- В рабочем дереве и HEAD секретов нет (проверено сканом по дереву):
  доступ только через `.env`/окружение, `.env` в `.gitignore`.
- **История не очищена**: токен и пароль БД лежат в коммите `2e547ba`,
  который является HEAD `main` и предком этой ветки. Любой клон их видит.
- Что сделано в этом PR: секрет удалён из кода, добавлен fail-fast на
  отсутствующий токен. Переписывание истории `main` (filter-repo +
  force-push по всем клонам) в этот PR **не входит** — это отдельная
  координируемая операция; remediate закрывается ротацией (токен,
  отозванный в BotFather, мёртв даже если остался в истории).

## Коммиты для ревью по частям

- `faa428a` — запускаемость и эскроу (первый заход).
- `11a61a5` — security/validation sweep (первый заход).
- `b816ae6` — docs: чек-лист + аудит денежного потока.
- `14b885b` — ledger, идемпотентность создания, callback-авторизация,
  NamedTuple, payment ids в JSON, обязательный `DATABASE_URL`.
- `0fba6e3` — Alembic 0001 (дедупликация, constraints, ledger, JSON),
  backup-скрипт, README.
- CI-коммит этого PR — GitHub Actions (pytest/ruff/black), форматирование
  black/ruff по всему репозиторию, line endings (`eol=lf`), гарды
  `None` в sell-флоу.

## Дополнение: флоу сделки (третий заход)

Главный пробел аудита денежного потока закрыт: state machine сделок
(`created → paid → completed | cancelled | expired | disputed`), атомарный
резерв объёма, эскроу-переходы с ledger, истечение по таймауту, история
сделок, рабочее меню «Купить». Коммиты: `33783e6` (DB-слой + миграция
0002 + тесты), `84b30f8` (хендлеры, клавиатуры, фоновая задача
истечения, Binance `/api/v3` + параллельные запросы — п.10). Осталось:
разрешение споров (`/disputes` для админов) и уведомления
контрагентам при смене статуса сделки добавлены позже; aiogram 3 /
Redis-FSM / разбиение монолитов — вне этого PR.
