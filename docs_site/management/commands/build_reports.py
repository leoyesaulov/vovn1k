"""
Команда build_reports: конвертирует отчёты .docx из REPORTS_DIR в HTML.

Примеры:
    python manage.py build_reports            # собрать изменившиеся отчёты
    python manage.py build_reports lab2 lab4  # только указанные
    python manage.py build_reports --force    # пересобрать всё заново

Команда идемпотентна: отчёт пропускается, если исходный файл и версия
сборщика не менялись с прошлой сборки. Сеть не используется, поэтому
команду можно выполнять при сборке Docker-образа.
"""
from django.core.management.base import BaseCommand, CommandError

from docs_site.builder import build_report, file_sha256, is_up_to_date
from docs_site.reports import REPORTS, get_report


class Command(BaseCommand):
    help = "Конвертирует отчёты Word (.docx) в HTML для раздела «Документация»."

    def add_arguments(self, parser):
        parser.add_argument("slugs", nargs="*", help="Слаги отчётов (по умолчанию — все): lab1 … lab6, coursework")
        parser.add_argument("--force", action="store_true", help="Пересобрать даже неизменившиеся отчёты")
        parser.add_argument(
            "--allow-missing",
            action="store_true",
            help="Не считать ошибкой отсутствие исходного файла (отчёт будет пропущен)",
        )

    def handle(self, *args, **options):
        reports = self._select(options["slugs"])
        built = skipped = 0
        missing = []

        for report in reports:
            if not report.source_path.exists():
                missing.append(report)
                self.stderr.write(self.style.WARNING(f"{report.slug}: нет исходного файла {report.source_path}"))
                continue
            if not options["force"] and is_up_to_date(report, file_sha256(report.source_path)):
                skipped += 1
                self.stdout.write(f"{report.slug}: без изменений, пропущен")
                continue

            meta = build_report(report)
            built += 1
            self.stdout.write(self.style.SUCCESS(
                f"{report.slug}: разделов в оглавлении — {len(meta['toc'])}, "
                f"рисунков — {meta['images']}, таблиц — {meta['tables']}"
            ))
            if options["verbosity"] > 1:
                for warning in meta["warnings"]:
                    self.stdout.write(f"  предупреждение: {warning}")

        self.stdout.write(f"Собрано: {built}, пропущено без изменений: {skipped}, нет исходника: {len(missing)}")
        if missing and not options["allow_missing"]:
            raise CommandError("Не найдены исходные файлы: " + ", ".join(r.filename for r in missing))

    @staticmethod
    def _select(slugs):
        if not slugs:
            return REPORTS
        unknown = [slug for slug in slugs if get_report(slug) is None]
        if unknown:
            raise CommandError("Неизвестные отчёты: " + ", ".join(unknown))
        return [get_report(slug) for slug in slugs]
