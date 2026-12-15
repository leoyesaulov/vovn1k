"""
Команда migrate_locked: применяет миграции под рекомендательной блокировкой PostgreSQL.

Пример (так её вызывает docker/entrypoint.sh):
    python manage.py migrate_locked --noinput

Если одновременно стартуют несколько контейнеров web (масштабирование,
перезапуск во время обновления), обычный migrate запустился бы в каждом
из них параллельно: два процесса пытаются создать одну и ту же таблицу,
и один из контейнеров падает с ошибкой. Здесь перед migrate берётся
pg_advisory_lock на отдельном соединении: второй процесс ждёт, пока первый
закончит, после чего его migrate ничего не делает.

На других СУБД (SQLite при разработке) migrate вызывается напрямую.
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import DEFAULT_DB_ALIAS, connections

# Ключ блокировки (произвольная константа, общая для всех экземпляров приложения)
MIGRATION_LOCK_KEY = 7_340_215_026


class Command(BaseCommand):
    help = "Применяет миграции (migrate), не допуская параллельного запуска на PostgreSQL."

    def add_arguments(self, parser):
        parser.add_argument(
            "--noinput", "--no-input",
            action="store_false",
            dest="interactive",
            help="Не задавать вопросов пользователю",
        )
        parser.add_argument(
            "--database",
            default=DEFAULT_DB_ALIAS,
            help="Псевдоним БД (по умолчанию default)",
        )

    def handle(self, *args, **options):
        alias = options["database"]
        migrate_options = {
            "interactive": options["interactive"],
            "database": alias,
            "verbosity": options["verbosity"],
        }
        if connections[alias].vendor != "postgresql":
            call_command("migrate", **migrate_options)
            return

        # Отдельное соединение: блокировка уровня сеанса живёт, пока оно открыто,
        # и не зависит от транзакций и переподключений, которые выполняет migrate.
        lock_connection = connections.create_connection(alias)
        try:
            with lock_connection.cursor() as cursor:
                if options["verbosity"] >= 1:
                    self.stdout.write("Ожидание блокировки миграций...")
                cursor.execute("SELECT pg_advisory_lock(%s)", [MIGRATION_LOCK_KEY])
                try:
                    call_command("migrate", **migrate_options)
                finally:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [MIGRATION_LOCK_KEY])
        finally:
            lock_connection.close()
