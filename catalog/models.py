"""Справочники: специальности, врачи, услуги (таблицы specialties, doctors, services)."""
from django.conf import settings
from django.db import models


class Specialty(models.Model):
    name = models.CharField("Название", max_length=100, unique=True)

    class Meta:
        verbose_name = "специальность"
        verbose_name_plural = "специальности"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Service(models.Model):
    """Услуга прейскуранта: наименование, цена, длительность."""

    name = models.CharField("Наименование", max_length=150)
    price = models.DecimalField("Цена, ₽", max_digits=10, decimal_places=2)
    duration_min = models.PositiveSmallIntegerField("Длительность, мин", default=30)

    class Meta:
        verbose_name = "услуга"
        verbose_name_plural = "услуги"
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="service_price_non_negative"),
        ]

    def __str__(self):
        return self.name


class Doctor(models.Model):
    """Профиль пользователя-врача: специальность, стаж, фото, перечень услуг."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="doctor", verbose_name="Пользователь"
    )
    specialty = models.ForeignKey(Specialty, on_delete=models.PROTECT, related_name="doctors", verbose_name="Специальность")
    experience_years = models.PositiveSmallIntegerField("Стаж, лет", default=0)
    photo = models.ImageField("Фото", upload_to="doctors/", blank=True)
    bio = models.TextField("О враче", blank=True)
    # Связь «многие ко многим» врачей и услуг (таблица doctor_services)
    services = models.ManyToManyField(Service, related_name="doctors", verbose_name="Услуги", db_table="doctor_services")

    class Meta:
        verbose_name = "врач"
        verbose_name_plural = "врачи"
        ordering = ["user__last_name", "user__first_name"]
        indexes = [models.Index(fields=["specialty"])]

    def __str__(self):
        return f"{self.user.full_name} ({self.specialty})"

    @property
    def full_name(self):
        return self.user.full_name

    @property
    def initials(self):
        """Инициалы для аватара, если фото не загружено."""
        return (self.user.last_name[:1] + self.user.first_name[:1]).upper()

    @property
    def experience_display(self):
        """Стаж с правильным склонением: «1 год», «3 года», «12 лет»."""
        n = self.experience_years
        if n % 10 == 1 and n % 100 != 11:
            word = "год"
        elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            word = "года"
        else:
            word = "лет"
        return f"{n} {word}"
