#!/bin/sh
# Ежедневное резервное копирование БД (НФТ «Надёжность»).
# Запускается в контейнере backup (образ postgres:16-alpine, см. docker-compose.yml).
#
# Переменные окружения:
#   POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_HOST, POSTGRES_PORT — подключение к БД;
#   BACKUP_TIME      — время ежедневного копирования ЧЧ:ММ (по умолчанию 03:00);
#   BACKUP_KEEP_DAYS — сколько дней хранить копии (по умолчанию 14);
#   BACKUP_DIR       — каталог копий внутри контейнера (по умолчанию /backups).
#
# Разовая копия вручную:  docker compose exec backup sh /backup.sh now
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_TIME="${BACKUP_TIME:-03:00}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
POSTGRES_HOST="${POSTGRES_HOST:-db}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
export PGPASSWORD="${POSTGRES_PASSWORD:-}"

mkdir -p "$BACKUP_DIR"

log() {
    echo "[backup] $(date '+%Y-%m-%d %H:%M:%S') $*"
}

# Создаёт сжатую копию medline_ГГГГ-ММ-ДД_ЧЧ-ММ-СС.sql.gz и удаляет устаревшие.
do_backup() {
    stamp="$(date '+%Y-%m-%d_%H-%M-%S')"
    target="$BACKUP_DIR/medline_${stamp}.sql"
    # --clean --if-exists: при восстановлении существующие таблицы пересоздаются
    if pg_dump -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
        --no-owner --clean --if-exists -f "$target.part"; then
        mv "$target.part" "$target"
        gzip -f "$target"
        log "создана копия ${target}.gz"
    else
        rm -f "$target.part"
        log "ОШИБКА: не удалось создать копию БД"
        return 1
    fi
    find "$BACKUP_DIR" -name 'medline_*.sql.gz' -type f -mtime +"$BACKUP_KEEP_DAYS" -exec rm -f {} \;
}

# Число секунд до ближайшего наступления BACKUP_TIME
seconds_until_next_run() {
    now="$(date +%s)"
    target="$(date -d "$BACKUP_TIME" +%s 2>/dev/null || echo "")"
    if [ -z "$target" ]; then
        echo 86400
        return
    fi
    if [ "$target" -le "$now" ]; then
        target=$((target + 86400))
    fi
    echo $((target - now))
}

if [ "${1:-}" = "now" ]; then
    do_backup
    exit $?
fi

# Ожидание готовности СУБД
until pg_isready -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1; do
    log "ожидание СУБД..."
    sleep 5
done

# Если за последние сутки копий не было (первый запуск, долгий простой) — делаем сразу
if [ -z "$(find "$BACKUP_DIR" -name 'medline_*.sql.gz' -type f -mtime -1 2>/dev/null)" ]; then
    do_backup || true
fi

log "ежедневное копирование в $BACKUP_TIME, хранение $BACKUP_KEEP_DAYS дн., каталог $BACKUP_DIR"
while true; do
    sleep "$(seconds_until_next_run)"
    do_backup || true
    # Пауза, чтобы не выполнить копирование дважды в одну и ту же минуту
    sleep 60
done
