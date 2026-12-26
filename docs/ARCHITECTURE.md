# Архитектура проекта

Монолит на aiogram 3.24: polling, асинхронный SQLAlchemy 2.0
(asyncpg/Postgres в проде, SQLite в тестах), FSM в Redis при
заданном `REDIS_URL`, иначе в памяти.
Код — ~8700 строк в `src/`, Alembic-миграции в `migrations/`, тесты —
`tests/` (145+, реальный DB-слой на временной SQLite).

## Точки входа

| Файл | Роль |
|---|---|
| `main.py` | `start_bot()`: polling (`skip_updates=True`), `on_startup`/`on_shutdown` (фоновые задачи, dispose engine), глобальный `errors_handler` |
| `loader.py` | Синглтоны `bot`/`dp`, `LoggingMiddleware`, `ParseMode.HTML` |
| `scripts/init_db.py` | Инициализация БД (Alembic) |
| `scripts/backup_postgres.py` | `pg_dump` → gzip + ротация |

## Слои и правила зависимостей

```
main.py / loader.py / scripts          entry points, синглтоны бота
        │
handlers/{user,CRUD} + keyboards/      aiogram-хендлеры и клавиатуры
        │  только через фасад ↓ (модели/NamedTuple из model.py допустимы)
processing/data_processing.py          фасад-антикоррупция: ~51 функция,
        │                              ~1/3 чистый passthrough, остальные —
        │                              маппинг строк в NamedTuple и проверки
database/dbase.py  (DExecute)          репозиторий: ~60 асинхронных методов,
        │                              все транзакции и движения денег
database/model.py                      ORM-модели + NamedTuple-строки +
        │                              parse_payment_ids (формат хранения)
database/dbsession.py                  синглтоны engine/sessionmaker
        │
settings/config.py                     leaf: env, fail-fast токен, ADMIN_IDS
system/check_crypto.py                 Binance-клиент (валидация листинга)
```

Поперёк слоёв:

- `src/filters/filter.py` — чистые хелперы (парсинг сумм, форматирование,
  семантика курсов `one_crypto_rate`); БД не знает, получает `datapro`
  параметром.
- `src/handlers/keyboards/` получают `datapro` аргументом (ручная DI).
- `src/system/middlewares/anti_spam.py` — `ThrottlingMiddleware`:
  бан (ленивое снятие истёкших) + троттлинг 2 с/хендлер на каждый
  message/callback **до** хендлеров. Порядок: Logging → Throttling.
- `src/system/middlewares/update_currency.py` — НЕ мидлварь, а фоновая
  задача цен (10 с): пары из листинга → Binance v3 → кросс-курсы через
  USDT → bulk-upsert.
- `src/system/deal_expiry.py` — фоновая задача истечения сделок (60 с).
- `src/system/ban_system.py`, `message_system.py` (тексты RU/EN/UK/KK/ES/UZ/AZ/TR/PT/ID;
  `lang_code` нормализуется в DB-слое — `normalize_lang_code` в `model.py`:
  чтение неподдерживаемых значений даёт `en` (варианты регистра/региона
  вида `uk-UA` приводятся к базовому коду), запись — только
  поддерживаемые коды),
  `src/states/state.py` (FSM-состояния).

Проверено AST-графом импортов: циклов нет; хендлеры не импортируют
`dbase`/`dbsession` (только `model`); `os.getenv` — только в
`settings/config.py`; секреты — только из env, `print` в коде нет.

## Ключевые решения и их границы

- **Деньги**: `Decimal` везде; каждое движение баланса/эскроу — строка
  ledger в той же транзакции; идемпотентность по уникальным ключам.
  Стейт-машина сделок и её гарды — в `DExecute.create_order`/
  `transition_order` (см. `docs/MONEY_FLOW_AUDIT.md`).
- **Регистрация хендлеров** — побочный эффект импорта в
  `src/handlers/__init__.py`. Забыть модуль = мёртвые хендлеры без
  ошибок; от этого страхует `tests/test_handler_registration.py`
  (паритет «файлы ↔ импорты» + счётчик зарегистрированных хендлеров).
- **Конфигурация**: обязательный `DATABASE_URL` лениво (при создании
  движка, не при импорте) — иначе тесты/линтеры не могут импортировать
  код без продакшн-env.
- **Фон и выключение**: задачи цен и истечения стартуют в `on_startup`,
  отменяются в `on_shutdown`; отмена во время HTTP-запроса количества
  не теряет (CancelledError не подкласс Exception в Python ≥3.8).

## Известный технический долг (осознанно, не чиним без причины)

- **`DExecute` — тонкий фасад** поверх repo-модулей
  (`users_repo`/`payments_repo`/`ads_repo`/`orders_repo`/`listing_repo`
  + общие хелперы в `_common.py`); god class распилен (PR #5).
- **`inline_keyboards.py`** (~1050 строк) и **`create_advertisement.py`**
  (~1000 строк, одна FSM-цепочка) — монолиты по одной теме.
- **FSM без `REDIS_URL` живёт в памяти процесса** (`MemoryStorage`):
  один инстанс, состояние теряется при рестарте. С `REDIS_URL`
  включается `RedisStorage` (aiogram 3, redis.asyncio) — состояние
  переживает рестарт и шарится между инстансами.
- **Колонка `ban_system.discription`** — опечатка в имени колонки БД;
  переименование требует миграции, оставлена ради совместимости.
- **Мидлварь + хендлеры дважды читают пользователя** (мидлварь — для
  языка/бана, хендлер — для своих нужд). Кандидат: проброс юзера через
  `data` мидлварей при росте нагрузки.
- **Он-чейн: автоматизирован только приём.** Депозиты BTC/USDT-TRON
  и ETH/USDT-ETH мониторит `deposit_monitor` (mempool.space /
  TronGrid / Blockscout), зачисление —
  ровно один раз по (txid, network) в `deposits_repo`. Вывод и свип
  средств с HD-адресов на основной кошелёк не автоматизированы;
  мастер-сид живёт только в `HD_WALLET_SEED` серверного `.env`.
- **Фасад `data_processing`** на ~1/3 чистый passthrough — плата за
  антикоррупционный слой; приемлемая при текущей кодовой базе.

## Тесты

`pytest` + `ruff` + `black` в CI (`.github/workflows/ci.yml`).
DB-слой тестируется на настоящей временной SQLite (`tests/dbsupport.py`),
Telegram/Binance/HTTP — фейками (`SimpleNamespace`, `AsyncMock`).
Покрытие хендлеров точечное (мидлвари, регистрация, листинг-админка);
основная масса тестов — DB-семантика денег и сделок.
