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
# (код возврата 1, если копию создать не удалось).
#
# После каждой успешной копии обновляется файл $BACKUP_DIR/.last_success;
# healthcheck контейнера (docker-compose.yml) проверяет, что свежая копия
# моложе 26 часов.
set -eu

# Копии содержат персональные данные пациентов: файлы создаются с правами 600,
# каталоги — 700 (доступ только владельцу).
umask 077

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

# Копии, созданные прежней версией скрипта (с правами 644), закрываются от чтения
chmod 700 "$BACKUP_DIR" 2>/dev/null || true
find "$BACKUP_DIR" -name 'medline_*' -type f -exec chmod 600 {} + 2>/dev/null || true

# Удаляет остатки прерванных копий: незавершённые *.part и несжатые *.sql
# (остаются, если контейнер остановили посреди копирования или не сработал gzip).
# Файлы моложе часа не трогаются — они могут принадлежать копии, которая
# выполняется прямо сейчас (например, ручной «now» во время плановой).
prune_leftovers() {
    find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'medline_*.part' -o -name 'medline_*.sql' \) \
        -mmin +60 -exec rm -f {} + 2>/dev/null || true
}

# Создаёт сжатую копию medline_ГГГГ-ММ-ДД_ЧЧ-ММ-СС.sql.gz и удаляет устаревшие.
# Каждый шаг проверяется явно: при вызове «do_backup || true» set -e внутри
# функции не действует, и без проверок ошибка gzip прошла бы незамеченной.
# Готовый файл .sql.gz появляется только целиком (через mv), поэтому
# недописанная копия никогда не выглядит как успешная.
do_backup() {
    prune_leftovers
    stamp="$(date '+%Y-%m-%d_%H-%M-%S')"
    target="$BACKUP_DIR/medline_${stamp}.sql"
    # --clean --if-exists: при восстановлении существующие таблицы пересоздаются
    if ! pg_dump -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
        --no-owner --clean --if-exists -f "$target.part"; then
        rm -f "$target.part"
        log "ОШИБКА: не удалось создать копию БД (pg_dump)"
        return 1
    fi
    if ! gzip -c "$target.part" > "$target.gz.part"; then
        rm -f "$target.part" "$target.gz.part"
        log "ОШИБКА: не удалось сжать копию БД (gzip)"
        return 1
    fi
    if ! mv "$target.gz.part" "$target.gz"; then
        rm -f "$target.part" "$target.gz.part"
        log "ОШИБКА: не удалось сохранить копию БД ${target}.gz"
        return 1
    fi
    rm -f "$target.part"
    touch "$BACKUP_DIR/.last_success" || true
    log "создана копия ${target}.gz"
    # Устаревшие копии удаляются только после успешной новой
    find "$BACKUP_DIR" -name 'medline_*.sql.gz' -type f -mtime +"$BACKUP_KEEP_DAYS" -exec rm -f {} \; || true
    return 0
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
    if do_backup; then
        exit 0
    fi
    exit 1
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
