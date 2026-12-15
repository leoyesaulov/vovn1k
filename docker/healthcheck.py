"""
Проверка работоспособности контейнера web (инструкция HEALTHCHECK в Dockerfile).

Запрашивает главную страницу у gunicorn напрямую и считает контейнер
исправным, только если сервер ответил кодом меньше 400. Ответы 4xx тоже
означают неисправность: например, 400 — Host не входит в DJANGO_ALLOWED_HOSTS
(сайт недоступен никому), 404 — сломана маршрутизация. Заголовок Host берётся из
DJANGO_ALLOWED_HOSTS, чтобы проверка не зависела от списка разрешённых
хостов; при HTTPS=1 передаётся X-Forwarded-Proto: https, чтобы не получить
перенаправление на HTTPS.
"""
import http.client
import os
import sys


def main():
    hosts = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost").split(",") if h.strip()]
    host = next((h.lstrip(".") for h in hosts if h != "*"), "localhost")
    headers = {"Host": host}
    if os.environ.get("HTTPS", "").strip().lower() in {"1", "true", "yes", "on"}:
        headers["X-Forwarded-Proto"] = "https"
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=5)
        conn.request("GET", "/", headers=headers)
        status = conn.getresponse().status
    except OSError as exc:
        print(f"Нет ответа от приложения: {exc}")
        return 1
    if status >= 400:
        print(f"Приложение вернуло ошибку {status}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
