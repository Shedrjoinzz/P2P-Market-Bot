# P2P Market Bot

Telegram-бот P2P-обмена криптовалюты (aiogram 2, PostgreSQL, SQLAlchemy async).

## Быстрый старт

Требования: Python 3.10+ (рекомендуется 3.11), PostgreSQL 14+.

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env             # Windows: copy .env.example .env
# заполните .env: BOT_TOKEN (новый, от @BotFather) и DATABASE_URL

python -m scripts.init_db        # создать таблицы
python main.py                   # запустить бота
```

База через docker (если нет локального Postgres):

```bash
docker compose up -d db          # поднимет postgres на ${POSTGRES_PORT:-5432}
python -m scripts.init_db
python main.py
```

> ⚠️ **Токен и пароль из старого `src/settings/config.py` скомпрометированы** —
> они лежат в истории git этого репозитория. Перевыпустите токен через
> `/revoke` в @BotFather и сменить пароль БД. Удаление секрета из кода не
> отменяет ротацию.

## Переменные окружения (`.env`)

| Переменная | Описание |
|---|---|
| `BOT_TOKEN` | Токен бота от @BotFather (обязательно) |
| `DATABASE_URL` | Строка подключения SQLAlchemy+asyncpg, например `postgresql+asyncpg://postgres:пароль@localhost:5432/p2p_market` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` / `POSTGRES_PORT` | Используются в `docker-compose.yml`; если `DATABASE_URL` не задан, URL для приложения собирается из них (хост `localhost`) |

Реальные переменные окружения имеют приоритет над `.env`. Если пароль БД
содержит спецсимволы (`@`, `:`, `/`, `#`…) — задавайте именно `DATABASE_URL`
и экранируйте пароль по правилам URL.

Файл `.env` добавлен в `.gitignore` — не коммитить.

## Начальные данные (seed)

`scripts/init_db.py` создаёт только пустые таблицы. Для работы бота нужны
как минимум:

- `crypto_listing` — поддерживаемые криптовалюты (`name`, `date`, `status = true`),
  например `BTC`, `ETH`, `USDT`;
- `payments` (админские способы оплаты) — `name`, `type`, `currency`;
- `limitations` — необязательные максимальные объёмы объявлений по
  криптовалютам: `limit_buy` — максимум для buy-объявлений, `limit_sell` —
  максимум для sell-объявлений (`name`, `limit_buy`, `limit_sell`). Если
  строки нет, проверка по максимуму пропускается (минимум объёма проверяется
  отдельно). ⚠️ Раньше семантика этих колонок нигде не была определена и
  buy-проверка ошибочно использовала `limit_sell` как минимум: пересмотрите
  существующие значения при деплое.

Курсы в `cryptocurrency_rates` подтягиваются фоновым обновлением с Binance
каждые 10 секунд после старта бота.

## Эскроу и баланс

- **Sell-объявление:** сумма атомарно списывается с баланса продавца
  (`UPDATE ... SET balance = balance - :count WHERE balance >= :count`)
  в той же транзакции, что и создание объявления. Не хватает баланса —
  объявление не создаётся. Несколько sell-объявлений на один и тот же
  баланс создать больше нельзя.
- **Buy-объявление:** не списывается (покупатель платит фиатом).
- **Удаление sell-объявления:** эскроу возвращается в той же транзакции;
  повторное удаление — no-op (деньги дважды не начисляются). Раньше
  обработчик начислял объём **любого** удалённого объявления (включая buy,
  который никогда не списывался) — теперь только sell.
- **Редактирование объёма sell:** списывается/возвращается только разница
  между новым и старым объёмом.

> ⚠️ **Существующие объявления:** sell-объявления, созданные до этого
> изменения, эскроу не списывали (списание было закомментировано). Перед
> деплоем сведите их вручную: либо спишите объёмы таких объявлений с
> балансов продавцов, либо удалите их **без** возврата. Иначе при удалении
> старое sell-объявление получит возврат эскроу, которого не было.

## Баны, доступ к объявлениям и ошибки

- **Баны:** `ban_system.date` — дата окончания бана. Бан активен, пока
  `date > сегодня`; в дату окончания и позже бан снимается лениво при
  первой проверке (строка удаляется), поэтому «пропущенный» день окончания
  больше не оставляет пользователя забаненным навсегда.
- **Middleware** (`ThrottlingMiddleware`) проверяет бан и троттлинг и для
  callback-запросов, и для текстовых сообщений (FSM-сценарии больше не
  обходят проверки).
- **Доступ к объявлениям:** все выборки и изменения в `edit_*`/`offers`
  ограничены владельцем (`id_user`); чужое объявление выглядит как
  несуществующее.
- **Ошибки:** необработанные исключения хендлеров логируются глобальным
  error handler (`main.py`), пользователю уходит общее сообщение об ошибке,
  а polling продолжается. Валидация пользовательского ввода отклоняет
  `NaN`/`Infinity` и неположительные числа (`parse_finite_positive_float`,
  `parse_limit_range` в `src/filters/filter.py`).

## Ограничения на существующей БД

Новые `UNIQUE`-ограничения (`users.id_user`, `cryptocurrency_rates.crypto`,
пара `(id_user, crypto)` в `crypto_balance`) появятся только при создании
таблиц через `scripts/init_db.py`. На существующей БД их можно добавить
после проверки дублей, например:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_id_user ON users (id_user);
CREATE UNIQUE INDEX IF NOT EXISTS uq_crypto_balance_user_crypto ON crypto_balance (id_user, crypto);
CREATE UNIQUE INDEX IF NOT EXISTS uq_cryptocurrency_rates_crypto ON cryptocurrency_rates (crypto);
```

Перед этим убедитесь, что дублей нет (`SELECT ... GROUP BY ... HAVING count(*) > 1`)
и удалите их вручную.

## Тесты

```bash
pip install -r requirements-dev.txt   # добавляет aiosqlite для тестов БД
python -m unittest discover -s tests -v
```

Тесты покрывают: форматирование чисел (`filter_decimal`), загрузку
конфига из окружения, singleton engine/sessionmaker, эскроу-логику
создания/удаления/редактирования объявлений, owner-scope выборок,
валидацию лимитов и чисел (NaN/Infinity), истечение банов, middleware
для callback и текстовых сообщений, глобальный error handler и
логирование — на временной SQLite-базе и моках aiogram-апдейтов.

## Структура

- `main.py`, `loader.py` — точка входа, polling.
- `src/settings/config.py` — конфиг из окружения/`.env`.
- `src/database/dbsession.py` — один engine/sessionmaker на процесс
  (`dispose_engine()` вызывается при остановке бота).
- `src/database/dbase.py` — доступ к БД (возвращает `None` для отсутствующих
  строк вместо исключений; атомарные операции баланса).
- `src/processing/data_processing.py` — тонкая прослойка над `dbase`.
- `src/handlers/...` — aiogram-хендлеры, клавиатуры, FSM-состояния.

## Известные ограничения

- FSM хранится в памяти (`MemoryStorage`): перезапуск бота теряет
  незавершённые сценарии создания объявления/оплаты.
- Стек на aiogram 2 (EOL); миграция на aiogram 3 — отдельная задача.
- `manual.txt` — устаревший список зависимостей, используйте `requirements.txt`.
