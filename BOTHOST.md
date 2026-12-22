# Деплой MarketBot на Bothost с PostgreSQL

Инструкция для репозитория <https://github.com/STAMBOLIDI-CERTIFIED/MarketBot.git>.
Рабочий бот: **@zahodka_market_bot** (ID `9126977782`); тестовый `@testBotMarket777bot` больше не используется.
Бот работает через **long polling**: домен, webhook и веб-интерфейс не нужны.

База данных — удалённая **PostgreSQL** (подключение через `DATABASE_URL`). Bothost запускает только контейнер бота; PostgreSQL обслуживается отдельно. Без `DATABASE_URL` бот продолжает работать на локальной SQLite (`DB_PATH`/`DATA_DIR`).

## 1. Тариф и что выбрать в форме создания

По [FAQ Bothost](https://bothost.ru/docs/faq) переменные окружения доступны на платных тарифах, а бесплатный тариф включает только long polling и одного бота. Для этого бота нужны `OWNER_ID`, `CHANNEL_ID`, `DATABASE_URL`, реквизиты и баннеры, поэтому нужен минимум тариф **«Базовый»**.

Откройте <https://bothost.ru/create-bot.php> и заполните форму:

| Поле | Значение |
|---|---|
| Название бота | `MarketBot` |
| Платформа | **Telegram** |
| Библиотека | **aiogram** (Python) |
| Bot Token | токен рабочего бота **@zahodka_market_bot** из BotFather (не тестового) |
| Git URL | `https://github.com/STAMBOLIDI-CERTIFIED/MarketBot.git` |
| Ветка | `main` |
| Главный файл (точка входа) | `run.py` — в блоке «Дополнительные настройки» |
| Собственный Dockerfile | **выключено** |
| Включить веб-интерфейс / админку / webhook | **выключено** |

Токен вставляется только в поле Bot Token и в переменные окружения Bothost — в Git он не попадает.

Перед проверкой магазина добавьте **@zahodka_market_bot** администратором канала с правом **«Управление личными сообщениями»**, включите Direct Messages в настройках канала, а продавец должен нажать `/start` в личке нового бота. Старые `file_id` тестового бота новому боту не подходят: баннеры уже переведены на локальные PNG из репозитория, а устаревшее фото товара очищено — при желании загрузите фото заново через `/admin`.

Bothost сам определит Python по `requirements.txt`, установит зависимости, соберёт образ и запустит `run.py`. Шрифты DejaVu для карточек уже лежат в `assets/fonts/`, поэтому системные шрифты в контейнере не требуются.

## 2. PostgreSQL: схема и данные

Для переноса используются два SQL-файла:

- `shopbot/schema_postgres.sql` — лежит в репозитории, создаёт все таблицы, колонки, первичные и внешние ключи, `UNIQUE`/`CHECK`-ограничения, индексы и identity-последовательности;
- `shopbot/data_postgres.sql` — локальный дамп текущих данных из SQLite; переносит данные и выставляет последовательности ID после импорта. В Git не коммитится и добавлен в `.gitignore`, потому что содержит персональные данные покупателей.

Таблицы: `categories`, `products`, `cart_items`, `sessions`, `orders`, `order_items`, `order_events`, `consents`, `processed_updates`.

Связи:

- `products.category_id → categories.id`;
- `cart_items.product_id → products.id ON DELETE CASCADE`;
- `order_items.order_id → orders.id ON DELETE CASCADE`;
- `order_events.order_id → orders.id ON DELETE CASCADE`;
- `order_items.product_id` намеренно хранится без внешнего ключа: это исторический снимок товара, и в старой базе есть строка заказа, ссылающаяся на уже удалённый товар.

Применить схему и данные можно к **пустой** базе PostgreSQL:

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction -f shopbot/schema_postgres.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f shopbot/data_postgres.sql
```

`data_postgres.sql` содержит `BEGIN/COMMIT` и рассчитан на одноразовый импорт в пустую базу. Не запускайте его повторно на уже заполненной базе. После импорта последовательности выставлены по `MAX(id)`: следующие ID — категории 14, товары 36, заказы и позиции 2, события 5.

Текущая удалённая база уже инициализирована и заполнена этими данными. Схема из репозитория нужна для восстановления или переноса на новый сервер; локальный дамп следует хранить вне Git и использовать только для разового импорта.

В удалённую PostgreSQL уже импортирован каталог из 14 товаров с 71 локальным фото, цветами и вариантами выбора; старые 31 товар скрыты (`is_active=0`) и сохранены для истории заказов. Фото лежат в `assets/products` и попадают в репозиторий, поэтому загружать их в Telegram не нужно. При обновлении кода на существующей базе новые колонки (`colors_note`, `option_kind`, `option_choices`, `photo_paths`, `selected_option`) добавляются автоматически при запуске. Повторный импорт каталога: `.venv/bin/python scripts/import_catalog.py --postgres` (требуется `openpyxl` из `requirements.txt`).

## 3. Переменные окружения

В панели бота откройте **«Переменные окружения»** и перенесите значения из локального `.env`. В Git и в переписку с репозиторием токены и реквизиты не попадают.

Обязательно:

```dotenv
OWNER_ID=...                       # Telegram ID продавца из .env
CHANNEL_ID=...                     # канал из .env (для проверки прав)
DATABASE_URL=postgresql://...      # строка подключения PostgreSQL (секрет)
DATA_DIR=/app/data                 # постоянная папка Bothost для photo_cache
SEED_DEMO=false                    # используем перенесённую БД, демо не нужны
```

`BOT_TOKEN` Bothost передаёт автоматически из поля «Bot Token»; отдельно добавлять его не нужно, если он уже есть в списке переменных. Если переменной нет — добавьте текущий токен вручную.

Если провайдер PostgreSQL требует SSL, добавьте параметр из его строки подключения (например, `?sslmode=require`). Пароль со спецсимволами должен быть URL-кодирован.

Также перенесите остальные параметры из `.env`, если они у вас заполнены:

```dotenv
OWNER_USERNAME=
SHOP_NAME=
BOT_USERNAME=
TIMEZONE=
LOG_LEVEL=
RESERVE_MINUTES=
DELIVERY_CDEK_SMALL_KOPECKS=
DELIVERY_CDEK_MEDIUM_KOPECKS=
DELIVERY_CDEK_LARGE_KOPECKS=
FREE_DELIVERY_FROM_KOPECKS=
PAYMENT_BANK=
PAYMENT_RECIPIENT=
PAYMENT_CARD=
PAYMENT_PHONE=
PRIVACY_URL=
CONSENT_VERSION=
SUPPORT_URL=
MENU_BANNER_FILE_ID=
CATALOG_BANNER_FILE_ID=
MENU_BANNER_PATH=assets/menu_banner.png
CATALOG_BANNER_PATH=assets/catalog_banner.png
ADMIN_IN_PRIVATE_ONLY=
EXPIRY_CHECK_SECONDS=
```

Не задавайте на Bothost `DB_PATH=data/shop.db`: при наличии `DATABASE_URL` SQLite не используется, а `DATA_DIR=/app/data` уже задаёт постоянную папку для кэша фото. Переменные `MENU_BANNER_FILE_ID` и `CATALOG_BANNER_FILE_ID` оставьте пустыми: старые значения принадлежали тестовому боту; баннеры будут браться из `MENU_BANNER_PATH` и `CATALOG_BANNER_PATH`.

## 4. Запуск и проверка

1. Создайте бота в Bothost и сразу нажмите **«Остановить»**.
2. Заполните переменные окружения из раздела 3; убедитесь, что `DATABASE_URL` и `OWNER_ID` заданы.
3. Нажмите **«Запустить»**.

В логах Bothost должно быть сообщение вида:

```text
bot @zahodka_market_bot is starting
```

Проверьте:

- в логах нет `Conflict: terminated by other getUpdates request` — значит, локальный бот остановлен и работает только один экземпляр;
- в логах нет `Ошибка запуска: BOT_TOKEN is empty` / `OWNER_ID is empty`;
- в логах нет ошибок подключения PostgreSQL (`connection failed`, `password authentication failed`, `DATABASE_URL задан, но psycopg не установлен`);
- Direct Messages канала отвечают на `/start`, каталог открывается с карточками и фото;
- меню и каталог показывают локальные баннеры;
- у бота нет предупреждения «cannot read channel» или «bot lacks the 'Manage Direct Messages' admin right»;
- товары и заказы видны в админке (`/admin`) — значит, бот подключился к PostgreSQL с перенесёнными данными.

Если каталог пуст, проверьте, что задан именно `DATABASE_URL` и что импорт выполнялся в ту же базу. Если фото не сохраняются между перезапусками, проверьте `DATA_DIR=/app/data`.

## 5. Обновления и резервные копии

- Обновление кода: `git push` в `main`, затем в Bothost нажмите **«Обновить из Git»**. На платных тарифах можно включить автоматическое обновление через GitHub webhook. `/app/data` при обновлении сохраняется.
- Резервная копия PostgreSQL:
  ```bash
  pg_dump "$DATABASE_URL" -Fc -f marketbot-$(date +%F).dump
  ```
  Восстановление: `pg_restore --clean --if-exists -d "$DATABASE_URL" marketbot-YYYY-MM-DD.dump`.
- `data/`, `.env`, `bot.log`, `.venv`, `.omo` добавлены в `.gitignore`; строка подключения к БД, токен и реквизиты в репозиторий не коммитятся.
- SQLite-режим остаётся резервным для локальной разработки: без `DATABASE_URL` бот использует `DB_PATH` или `DATA_DIR/shop.db`.
