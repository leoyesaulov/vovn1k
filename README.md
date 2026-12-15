# «МедЛайн» — электронная запись на приём в частную клинику

Веб-система записи пациентов к врачам частной клиники «МедЛайн»: каталог врачей
и услуг, расписание, онлайн-запись, оплата услуг, обращения в поддержку и журнал
событий.

Проект выполнен в рамках курсовой работы **«Проектирование системы электронной
записи на приём в частную клинику»** по дисциплине «Разработка программного
обеспечения» (ДГТУ, факультет «Информатика и вычислительная техника», кафедра
«Кибербезопасность информационных систем», группа ВИ-32, обучающийся
Карбышев В. Ю., руководитель — ст. преподаватель Осмоловская Н. С.).

## Возможности по ролям

| Роль | Что доступно |
|------|--------------|
| Гость | Просмотр врачей, специальностей, услуг и цен; регистрация с согласием на обработку персональных данных; вход по e-mail или телефону |
| Клиент (пациент) | Запись к врачу на свободное время (не далее 60 дней вперёд), изменение и отмена записи, «Мои записи» со статусами записи и оплаты, оплата услуги или приёма банковской картой, обращения в поддержку |
| Врач | Ведение собственного расписания (открытие и закрытие слотов по 30 минут), просмотр записей пациентов, отмена записи |
| Администратор клиники | Управление записями и оплатой (поиск, запись пациента, перенос, отметка оплаты, возврат), ответы на обращения клиентов, журнал событий |
| Системный администратор | Панель Django (`/django-admin/`): справочники специальностей, услуг и врачей, учётные записи |

Раздел «Документация» (`/docs/`) содержит отчёты по лабораторным работам и
курсовой работе, автоматически сконвертированные из Word в HTML.

## Технологии

- Python 3.12, Django 5.2 (ORM, миграции, формы, защита от CSRF/XSS, хэширование паролей PBKDF2);
- PostgreSQL 16 (в разработке и тестах — SQLite);
- gunicorn — сервер приложений, nginx — обратный прокси и раздача статики;
- Docker и Docker Compose — развёртывание одной командой;
- mammoth — конвертация отчётов .docx в HTML;
- HTML5, CSS3, JavaScript без фреймворков, адаптивная вёрстка (Material Design).

## Структура проекта

| Файл или каталог | Назначение |
|------------------|------------|
| `docker-compose.yml`, `Dockerfile`, `.env.example` | Контейнеры приложения, БД, прокси и резервного копирования; параметры развёртывания |
| `docker/` | `entrypoint.sh` (миграции, статика, демо-данные), `nginx.conf`, `backup.sh`, `healthcheck.py` |
| `manage.py`, `config/` | Точка входа Django, настройки, корневые маршруты, WSGI |
| `accounts/` | Пользователи и роли, регистрация, вход по e-mail или телефону |
| `catalog/` | Специальности, услуги, врачи; команда `seed_demo` |
| `schedule/` | Слоты расписания врачей |
| `appointments/` | Запись на приём (с блокировкой слота и уникальным индексом) |
| `payments/` | Платежи; `payments/gateway/` — заглушка и клиент тестового контура банка |
| `support/` | Обращения в поддержку |
| `audit/` | Журнал значимых событий |
| `docs_site/` | Раздел «Документация»; команда `build_reports` |
| `reports/` | Исходные отчёты .docx |
| `templates/`, `static/` | Шаблоны страниц, стили, скрипты, изображения |
| `*/migrations/` | Миграции БД |
| `*/tests/` | Автоматические тесты |

## Быстрый старт (Docker)

Требуется Linux, macOS или Windows с Docker и Docker Compose v2.

```bash
cp .env.example .env
# Отредактируйте .env: как минимум DJANGO_SECRET_KEY, POSTGRES_PASSWORD
# и при необходимости APP_PORT / DJANGO_CSRF_TRUSTED_ORIGINS
python3 -c "import secrets; print(secrets.token_urlsafe(50))"   # новый секретный ключ

docker compose up -d --build
docker compose ps
```

После запуска откройте `http://localhost:8000` (или `http://localhost:<APP_PORT>`).

При старте контейнер `web` автоматически:

1. дожидается готовности PostgreSQL;
2. применяет миграции;
3. обновляет статические файлы в общем с nginx томе;
4. при `SEED_DEMO=1` загружает демонстрационные данные (повторно — без дубликатов,
   расписание врачей продлевается на 60 дней вперёд).

Журналы: `docker compose logs -f web`. Перезапуск: `docker compose restart`.
Остановка: `docker compose down` (данные БД в томе `pgdata` сохраняются;
`docker compose down -v` удаляет тома вместе с данными).

### Схема контейнеров

```
браузер ──► nginx :APP_PORT ──► web (gunicorn :8000) ──► db (PostgreSQL)
              │  /static/, /media/ — из томов static и media
backup ── ежедневно pg_dump ──► ./backups
```

Порт приложения (`web:8000`) и порт БД наружу не публикуются: снаружи доступен
только nginx.

### Изменение порта

1. В `.env` задайте `APP_PORT`, например `APP_PORT=8080`.
2. Обновите доверенные источники CSRF под новый адрес:
   `DJANGO_CSRF_TRUSTED_ORIGINS=http://localhost:8080,http://127.0.0.1:8080`.
   При доступе по имени или IP сервера добавьте их в `DJANGO_ALLOWED_HOSTS` и
   `DJANGO_CSRF_TRUSTED_ORIGINS` (например, `http://192.168.1.10:8080`).
3. Примените: `docker compose up -d`.

## Демонстрационные учётные записи

Создаются командой `seed_demo` (при `SEED_DEMO=1` — автоматически). Пароль у всех
один — значение `DEMO_PASSWORD` из `.env` (в образце — `Medline2026`). Если
`DEMO_PASSWORD` пуст, пароль генерируется и выводится в журнал
`docker compose logs web` один раз.

| Роль | Логин |
|------|-------|
| Администратор клиники (и панель Django) | `admin@medline.local` |
| Клиент | `client@medline.local` или телефон `+7 (900) 000-00-01` |
| Врач-терапевт | `ivanova@medline.local`, `novikov@medline.local` |
| Кардиолог | `petrov@medline.local` |
| Невролог | `smirnova@medline.local` |
| Офтальмолог | `kuznetsov@medline.local` |
| Стоматолог | `volkova@medline.local` |
| Педиатр | `morozov@medline.local` |
| Дерматолог | `lebedeva@medline.local` |

У демо-клиента есть три записи: одна оплаченная и две неоплаченные. Платёжный
сервис в режиме `PAYMENT_MODE=stub` работает как заглушка без списания денег.

Пароли уже созданных учётных записей при повторных запусках не меняются. Чтобы
пересоздать демо-данные (удаляются только учётные записи `@medline.local` и
связанные с ними записи, платежи и расписание):

```bash
docker compose exec web python manage.py seed_demo --reset
```

Для боевой эксплуатации установите `SEED_DEMO=0` и создайте учётные записи
вручную: `docker compose exec web python manage.py createsuperuser`, далее
врачи и администраторы клиники заводятся в панели Django.

## Локальная разработка без Docker

```bash
python3.12 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export DJANGO_DEBUG=1                # Windows PowerShell: $env:DJANGO_DEBUG=1
python manage.py migrate
python manage.py build_reports       # отчёты для раздела «Документация»
python manage.py seed_demo --password Medline2026
python manage.py runserver           # http://127.0.0.1:8000
```

Без переменной `POSTGRES_DB` используется SQLite (`db.sqlite3`). Чтобы работать
с PostgreSQL, задайте `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`,
`POSTGRES_HOST`, `POSTGRES_PORT`.

## Тесты

```bash
DJANGO_DEBUG=1 python manage.py test                 # все тесты
DJANGO_DEBUG=1 python manage.py test catalog         # тесты одного приложения
docker compose exec web python manage.py test        # внутри контейнера (на PostgreSQL)
```

## Резервное копирование и восстановление БД

Контейнер `backup` ежедневно (время — `BACKUP_TIME`, по умолчанию 03:00)
создаёт сжатую копию `backups/medline_ГГГГ-ММ-ДД_ЧЧ-ММ-СС.sql.gz` и удаляет
копии старше `BACKUP_KEEP_DAYS` дней. При первом запуске копия создаётся сразу.
Копии рекомендуется регулярно переносить за пределы сервера и хранить в
зашифрованном виде.

Внеплановая копия (например, перед обновлением):

```bash
docker compose exec backup sh /backup.sh now
# или вручную в файл backup.sql:
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > backup.sql
```

**Восстановление заменяет текущие данные**: записи и платежи, созданные после
снятия копии, будут утрачены.

```bash
# 1. Остановить приложение, оставив СУБД
docker compose stop nginx web backup

# 2а. Восстановить из ежедневной копии (она сама удаляет и пересоздаёт таблицы)
gunzip -c backups/medline_2026-12-15_03-00-00.sql.gz \
  | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

# 2б. Либо из ручной копии backup.sql — сначала пересоздать пустую базу
docker compose exec db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < backup.sql

# 3. Запустить приложение (миграции применятся автоматически)
docker compose up -d
```

Затем выполните проверку работоспособности и сверьте платежи за период после
создания копии с данными платёжного шлюза.

## Развёртывание с HTTPS

Обмен данными в эксплуатации должен идти только по HTTPS. TLS терминируется на
внешнем обратном прокси (nginx/Caddy/Traefik на хосте или балансировщик), который
перенаправляет запросы на `http://127.0.0.1:<APP_PORT>` и передаёт заголовок
`X-Forwarded-Proto: https`. В `.env`:

```dotenv
HTTPS=1
SECURE_SSL_REDIRECT=1
DJANGO_ALLOWED_HOSTS=medline.example.ru
DJANGO_CSRF_TRUSTED_ORIGINS=https://medline.example.ru
```

При `HTTPS=1` cookie сессии и CSRF передаются только по HTTPS и включается HSTS
(`SECURE_HSTS_SECONDS`). Чтобы журнал событий видел реальные IP клиентов, в
`docker/nginx.conf` укажите адрес внешнего прокси (`set_real_ip_from`) — см.
комментарий в файле. Порт `APP_PORT` в этом случае стоит открыть только для
внешнего прокси (например, `APP_PORT=127.0.0.1:8000`).

## Раздел «Документация»

Отчёты по лабораторным работам и пояснительная записка курсовой работы лежат в
`reports/` в формате Word. Команда `python manage.py build_reports` конвертирует
их в HTML (`docs_site/generated/`) с оглавлением, а рисунки сохраняет в
`docs_site/static/reports/`. При сборке Docker-образа команда выполняется
автоматически перед `collectstatic`, поэтому в контейнере раздел `/docs/`
доступен сразу. После изменения отчёта пересоберите образ:
`docker compose up -d --build`.
