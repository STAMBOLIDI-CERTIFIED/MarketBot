# Деплой MarketBot на Bothost

Инструкция для репозитория <https://github.com/STAMBOLIDI-CERTIFIED/MarketBot.git>.
Рабочий бот: **@zahodka_market_bot** (ID `9126977782`); тестовый `@testBotMarket777bot` больше не используется.
Бот работает через **long polling**: домен, webhook и веб-интерфейс не нужны.

## 1. Тариф и что выбрать в форме создания

По [FAQ Bothost](https://bothost.ru/docs/faq) переменные окружения доступны на платных тарифах, а бесплатный тариф включает только long polling и одного бота. Для этого бота нужны `OWNER_ID`, `CHANNEL_ID`, реквизиты и баннеры, поэтому нужен минимум тариф **«Базовый»**.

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

## 2. Переменные окружения

В панели бота откройте **«Переменные окружения»** и перенесите значения из локального `.env`. В Git и в переписку с репозиторием токены и реквизиты не попадают.

Обязательно:

```dotenv
OWNER_ID=...                       # Telegram ID продавца из .env
CHANNEL_ID=...                     # канал из .env (для проверки прав)
DB_PATH=/app/data/shop.db          # постоянная папка Bothost
SEED_DEMO=false                    # используем перенесённую БД, демо не нужны
```

`BOT_TOKEN` Bothost передаёт автоматически из поля «Bot Token»; отдельно добавлять его не нужно, если он уже есть в списке переменных. Если переменной нет — добавьте текущий токен вручную.

Также перенесите остальные параметры из `.env`, если они у вас заполнены:

```dotenv
OWNER_USERNAME=
SHOP_NAME=
BOT_USERNAME=
TIMEZONE=
LOG_LEVEL=
RESERVE_MINUTES=
DELIVERY_CDEK_KOPECKS=
DELIVERY_POST_KOPECKS=
DELIVERY_COURIER_KOPECKS=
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

Не переносите `DB_PATH=data/shop.db` из локального `.env`: на Bothost путь должен быть `/app/data/shop.db`. Альтернатива — убрать `DB_PATH` и задать `DATA_DIR=/app/data` (тогда код сам возьмёт `/app/data/shop.db`). Переменные `MENU_BANNER_FILE_ID` и `CATALOG_BANNER_FILE_ID` оставьте пустыми: старые значения принадлежали тестовому боту; баннеры будут браться из `MENU_BANNER_PATH` и `CATALOG_BANNER_PATH`.

## 3. Перенос существующей базы

В локальной БД уже есть товары, заказы и сессии. Она не хранится в Git (`data/` в `.gitignore`) — её нужно загрузить через файловый менеджер Bothost.

Перед финальным переносом остановите локального бота, чтобы он не принял новые заказы после снятия копии и не конфликтовал с Bothost за Telegram long polling. Затем в папке проекта выполните:

```bash
.venv/bin/python - <<'PY'
import sqlite3
from pathlib import Path

snapshot = Path("data/shop.db.bothost")
snapshot.unlink(missing_ok=True)
src = sqlite3.connect("data/shop.db")
dst = sqlite3.connect(snapshot)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
print(snapshot)
PY
```

Почему так: рабочий `data/shop.db` использует WAL, и простое копирование одного файла может потерять последние заказы. `sqlite3.backup()` делает целостный одиночный снимок.

Затем:

1. Создайте бота в Bothost и сразу нажмите **«Остановить»**.
2. Откройте файловый менеджер Bothost и загрузите `data/shop.db.bothost` в `/app/data/shop.db`.
3. Если в `/app/data` уже появились `shop.db-wal` или `shop.db-shm` от первого запуска — удалите их.
4. Убедитесь, что `DB_PATH=/app/data/shop.db` и `SEED_DEMO=false`.
5. Нажмите **«Запустить»**.

`data/photo_cache` загружать не нужно: фотографии товаров с актуальными `photo_file_id` перекачаются из Telegram в `/app/data/photo_cache`. Старое фото товара «Очки с камерой» было привязано к тестовому боту и очищено — загрузите новое через `/admin`. Баннеры меню и каталога берутся из локальных файлов `assets/menu_banner.png` и `assets/catalog_banner.png` (переменные `MENU_BANNER_PATH` и `CATALOG_BANNER_PATH`), поэтому старые `FILE_ID` можно не задавать.

## 4. Проверка после запуска

В логах Bothost должно быть сообщение вида:

```text
bot @zahodka_market_bot is starting
```

Проверьте:

- в логах нет `Conflict: terminated by other getUpdates request` — значит, локальный бот остановлен и работает только один экземпляр;
- в логах нет `Ошибка запуска: BOT_TOKEN is empty` / `OWNER_ID is empty`;
- Direct Messages канала отвечают на `/start`, каталог открывается с карточками и фото;
- меню и каталог показывают локальные баннеры;
- у бота нет предупреждения «cannot read channel» или «bot lacks the 'Manage Direct Messages' admin right»;
- товары и заказы видны в админке (`/admin`) — значит, база загрузилась.

Если каталог открывается без фото, проверьте `DB_PATH` и загрузку `shop.db` в `/app/data/`, затем повторите запуск.

## 5. Обновления и резервные копии

- Обновление кода: `git push` в `main`, затем в Bothost нажмите **«Обновить из Git»**. На платных тарифах можно включить автоматическое обновление через GitHub webhook. `/app/data` при обновлении сохраняется.
- Резервная копия: остановите бота, скачайте `/app/data/shop.db` через файловый менеджер (или используйте `sqlite3 .backup` внутри контейнера). Не копируйте БД в Git.
- `data/`, `.env`, `bot.log`, `.venv`, `.omo` добавлены в `.gitignore`; `.env` с токеном и реквизитами в репозиторий не коммитится.
