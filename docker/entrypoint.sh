#!/bin/sh
# Точка входа контейнера web: подготовка БД и статических файлов,
# затем запуск переданной команды (по умолчанию — gunicorn).
set -e

cd /app

# Число рабочих процессов gunicorn (gunicorn читает WEB_CONCURRENCY)
export WEB_CONCURRENCY="${WEB_CONCURRENCY:-${GUNICORN_WORKERS:-3}}"

echo "[entrypoint] Ожидание базы данных (не более ${DB_WAIT_TIMEOUT:-60} с)..."
python - <<'PY'
import os
import sys
import time

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.db import connection
from django.db.utils import OperationalError

timeout = int(os.environ.get("DB_WAIT_TIMEOUT", "60"))
deadline = time.monotonic() + timeout
while True:
    try:
        connection.ensure_connection()
        break
    except OperationalError as exc:
        if time.monotonic() >= deadline:
            print(f"[entrypoint] База данных недоступна за {timeout} с: {exc}", file=sys.stderr)
            sys.exit(1)
        time.sleep(2)
print("[entrypoint] База данных доступна.")
PY

# migrate_locked (core/management/commands) — это migrate под рекомендательной
# блокировкой PostgreSQL: несколько одновременно стартующих контейнеров web
# не применяют миграции параллельно.
echo "[entrypoint] Применение миграций..."
python manage.py migrate_locked --noinput

# Том staticfiles общий с nginx: при каждом запуске он обновляется файлами
# текущей версии образа (при первом создании тома Docker копирует их сам).
# --clear удаляет файлы прошлой версии, которых в новой версии уже нет
# (в том числе рисунки отчётов, удалённые из документации).
echo "[entrypoint] Сбор статических файлов..."
python manage.py collectstatic --noinput --clear -v 0

if [ "${SEED_DEMO:-0}" = "1" ]; then
    # Команда идемпотентна: существующие данные не дублируются,
    # расписание врачей продлевается на горизонт записи.
    echo "[entrypoint] Загрузка демонстрационных данных..."
    python manage.py seed_demo
fi

echo "[entrypoint] Запуск: $*"
exec "$@"
