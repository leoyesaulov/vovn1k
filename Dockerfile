# Образ приложения «МедЛайн»: Django + gunicorn.
# Статические файлы раздаёт nginx (см. docker-compose.yml и docker/nginx.conf).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    STATIC_ROOT=/app/staticfiles \
    MEDIA_ROOT=/app/media

WORKDIR /app

# Непривилегированный пользователь, от имени которого работает приложение
RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --shell /usr/sbin/nologin app

# Зависимости ставятся отдельным слоем — он кэшируется, пока не изменятся
# requirements.txt и requirements.lock. Файл ограничений requirements.lock фиксирует
# точные версии всех пакетов, поэтому повторная сборка даёт тот же набор пакетов.
# psycopg[binary] поставляется готовым колесом, компилятор не нужен.
COPY requirements.txt requirements.lock ./
RUN pip install -r requirements.txt -c requirements.lock

COPY . .

# Сборка при создании образа:
#  1) отчёты (reports/*.docx) конвертируются в HTML для раздела «Документация»;
#  2) статические файлы собираются в STATIC_ROOT.
# Временный небезопасный ключ задаётся только для этой команды и в образе не сохраняется.
RUN sed -i 's/\r$//' docker/entrypoint.sh \
    && chmod +x docker/entrypoint.sh \
    && DJANGO_ALLOW_INSECURE_KEY=1 python manage.py build_reports \
    && DJANGO_ALLOW_INSECURE_KEY=1 python manage.py collectstatic --noinput \
    && mkdir -p "$MEDIA_ROOT" \
    && chown -R app:app "$STATIC_ROOT" "$MEDIA_ROOT"

USER app

EXPOSE 8000

# Проверка работоспособности: главная страница отвечает без ошибки сервера
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD ["python", "/app/docker/healthcheck.py"]

ENTRYPOINT ["/app/docker/entrypoint.sh"]

# Число рабочих процессов задаётся переменной GUNICORN_WORKERS (по умолчанию 3),
# entrypoint передаёт её gunicorn через WEB_CONCURRENCY.
CMD ["gunicorn", "config.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--access-logfile", "-", \
     "--error-logfile", "-", \
     "--timeout", "60"]
