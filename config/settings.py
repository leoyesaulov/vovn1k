"""
Настройки системы «МедЛайн» — электронная запись на приём в частную клинику.

Все параметры, зависящие от среды (секретный ключ, БД, хосты, режим HTTPS,
режим платёжного сервиса), читаются из переменных окружения (файл .env).
Если переменная POSTGRES_DB не задана, используется SQLite — это удобно
для локальной разработки и запуска тестов без контейнеров.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    """Читает логическое значение из окружения (1/true/yes/on)."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    """Читает список значений, разделённых запятыми."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


# --- Основные параметры ---------------------------------------------------
DEBUG = env_bool("DJANGO_DEBUG", default=False)
# Временный ключ допустим только в режиме отладки и при сборке образа (DJANGO_ALLOW_INSECURE_KEY=1)
ALLOW_INSECURE_KEY = DEBUG or env_bool("DJANGO_ALLOW_INSECURE_KEY")
SECRET_KEY_MIN_LENGTH = 50
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")


def secret_key_problem(key):
    """Причина, по которой ключ непригоден для промышленного запуска, или None."""
    if not key:
        return "не задана переменная окружения DJANGO_SECRET_KEY"
    if key == "change-me" or key.startswith("django-insecure"):
        return "DJANGO_SECRET_KEY содержит значение-пример — сгенерируйте собственный ключ"
    if len(key) < SECRET_KEY_MIN_LENGTH:
        return f"DJANGO_SECRET_KEY короче {SECRET_KEY_MIN_LENGTH} символов"
    return None


if not ALLOW_INSECURE_KEY:
    # Со слабым или известным ключом подпись сессий и CSRF-токенов можно подделать
    if problem := secret_key_problem(SECRET_KEY):
        from django.core.exceptions import ImproperlyConfigured

        raise ImproperlyConfigured(
            f"Небезопасный секретный ключ: {problem}. "
            "Пример генерации: python -c \"import secrets; print(secrets.token_urlsafe(50))\""
        )
elif not SECRET_KEY:
    SECRET_KEY = "dev-only-insecure-key-do-not-use-in-production"

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    # Приложения системы (таблица 7 РПЗ)
    "accounts",
    "catalog",
    "schedule",
    "appointments",
    "payments",
    "support",
    "audit",
    "docs_site",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- База данных ----------------------------------------------------------
if os.environ.get("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["POSTGRES_DB"],
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "db"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            # Транзакция сразу берёт блокировку записи: select_for_update в SQLite не работает,
            # и без этого параллельные бронирования получают «database is locked»
            "OPTIONS": {"transaction_mode": "IMMEDIATE"},
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Пользователи и аутентификация ---------------------------------------
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backends.EmailOrPhoneBackend"]
LOGIN_URL = "accounts:login"
LOGOUT_REDIRECT_URL = "catalog:doctors"

# Хэширование паролей (РПЗ, п. 2.3.3): PBKDF2 — рекомендованный Django алгоритм
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

# Правила пароля из ЛР №3 (табл. 1.1): 8–32 символа, минимум одна буква и одна цифра.
# Дополнительно отклоняются распространённые пароли и пароли, похожие на e-mail или ФИО.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "accounts.validators.LengthAndCompositionValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
]

# Ссылка для смены пароля из письма действует 1 час и только один раз
PASSWORD_RESET_TIMEOUT = 60 * 60

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 60 * 60 * 8  # рабочая смена
SESSION_EXPIRE_AT_BROWSER_CLOSE = False

# --- Режим HTTPS (обмен по HTTPS — НФТ «Безопасность») --------------------
# Включается переменной HTTPS=1, когда TLS терминируется на обратном прокси.
if env_bool("HTTPS"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", default=False)
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# --- Локализация ----------------------------------------------------------
LANGUAGE_CODE = "ru"
TIME_ZONE = os.environ.get("TIME_ZONE", "Europe/Moscow")
USE_I18N = True
USE_TZ = True

# --- Статические и загружаемые файлы --------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = Path(os.environ.get("STATIC_ROOT", BASE_DIR / "staticfiles"))
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))

# --- Отчёты (раздел «Документация») ---------------------------------------
REPORTS_DIR = BASE_DIR / "reports"  # исходные .docx
REPORTS_BUILD_DIR = BASE_DIR / "docs_site" / "generated"  # HTML после конвертации

# --- Параметры предметной области ------------------------------------------
BOOKING_HORIZON_DAYS = 60  # запись не далее чем на 60 дней вперёд (ФТ-4)
SLOT_MINUTES = 30  # длительность слота расписания
SCHEDULE_DAY_START = "07:00"  # допустимые границы приёма (п. 2.1.2)
SCHEDULE_DAY_END = "21:00"

# Режим платёжного сервиса: stub — заглушка, bank — тестовый контур банка
PAYMENT_MODE = os.environ.get("PAYMENT_MODE", "stub")
PAYMENT_BANK_URL = os.environ.get("PAYMENT_BANK_URL", "")
PAYMENT_BANK_TOKEN = os.environ.get("PAYMENT_BANK_TOKEN", "")

# --- Электронная почта (письма для восстановления пароля) ------------------
# В режиме отладки письма по умолчанию выводятся в консоль; на сервере — SMTP.
# EMAIL_BACKEND из окружения задаёт способ отправки явно в любом режиме.
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND") or (
    "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = os.environ.get("EMAIL_HOST") or "localhost"
EMAIL_PORT = int(os.environ.get("EMAIL_PORT") or 25)
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS")
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL")
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT") or 10)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL") or "МедЛайн <noreply@medline.example>"

# --- Журналирование -------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
