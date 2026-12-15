"""
Платежи с неизвестным результатом за пределами модуля оплаты: зависший платёж
«Не оплачена», запрет отмены записи до сверки с банком, меню и фильтр
администратора, подписи журнала событий.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from appointments import services as booking
from appointments.models import Appointment
from audit.labels import action_label, object_label
from payments import services
from payments.models import Payment

from .factories import PASSWORD, make_appointment, make_doctor, make_user


def _payment(appt, status, kind="service", age=None):
    payment = Payment.objects.create(
        appointment=appt, kind=kind, amount=Decimal("2500.00"), status=status,
        external_id=f"ml-{appt.pk}-{kind}-{uuid.uuid4().hex}", card_last4="1111",
    )
    if age is not None:
        # updated_at выставляется автоматически, поэтому «состариваем» платёж через update()
        Payment.objects.filter(pk=payment.pk).update(updated_at=timezone.now() - age)
        payment.refresh_from_db()
    return payment


class UnresolvedPaymentTests(TestCase):
    def setUp(self):
        self.client_user = make_user("client@clinic.test")
        self.admin = make_user("admin@clinic.test", role="admin", last_name="Админов")
        doctor, service = make_doctor()
        self.appt = make_appointment(self.client_user, doctor, service)

    def test_fresh_pending_is_not_resolvable_but_stale_is(self):
        fresh = _payment(self.appt, Payment.Status.PENDING)
        self.assertFalse(fresh.needs_check)
        with self.assertRaises(services.PaymentError):
            services.resolve_unknown(fresh, charged=False, actor=self.admin)

        stale = _payment(self.appt, Payment.Status.PENDING, kind="visit", age=timedelta(minutes=30))
        self.assertTrue(stale.needs_check)
        services.resolve_unknown(stale, charged=True, actor=self.admin)
        stale.refresh_from_db()
        self.assertEqual(stale.status, Payment.Status.PAID)

    def test_stale_pending_shows_as_unknown_state(self):
        _payment(self.appt, Payment.Status.PENDING, age=timedelta(hours=1))
        appt = Appointment.objects.prefetch_related("payments").get(pk=self.appt.pk)
        self.assertEqual(services.payment_state(appt), "unknown")

    def test_new_payment_blocked_while_previous_operation_unfinished(self):
        _payment(self.appt, Payment.Status.PENDING, age=timedelta(hours=1))
        with self.assertRaises(services.PaymentError):
            services.mark_paid(self.appt, "service", actor=self.admin)

    def test_cancel_blocked_while_payment_unknown(self):
        _payment(self.appt, Payment.Status.UNKNOWN)
        for actor in (self.client_user, self.admin):
            with self.assertRaises(booking.BookingError):
                booking.cancel(self.appt, actor=actor)
        self.appt.refresh_from_db()
        self.assertNotEqual(self.appt.status, Appointment.Status.CANCELLED)

    def test_admin_cancel_view_reports_unknown_payment_without_500(self):
        _payment(self.appt, Payment.Status.UNKNOWN)
        self.client.login(username="admin@clinic.test", password=PASSWORD)
        response = self.client.post(reverse("payments:admin_appointment_cancel", args=[self.appt.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "требует проверки")
        self.appt.refresh_from_db()
        self.assertNotEqual(self.appt.status, Appointment.Status.CANCELLED)

    def test_admin_list_menu_and_filter(self):
        _payment(self.appt, Payment.Status.UNKNOWN)
        self.client.login(username="admin@clinic.test", password=PASSWORD)
        response = self.client.get(reverse("appointments:admin_list"))
        row = next(r for r in response.context["rows"] if r["appointment"].pk == self.appt.pk)
        self.assertNotIn("service", [u["kind"] for u in row["unpaid"]])
        self.assertFalse(row["can_cancel"])
        self.assertContains(response, reverse("payments:admin_resolve", args=[self.appt.payments.get().pk]))

        response = self.client.get(reverse("appointments:admin_list"), {"payment": "unknown"})
        self.assertEqual([r["appointment"].pk for r in response.context["rows"]], [self.appt.pk])
        response = self.client.get(reverse("appointments:admin_list"), {"payment": "unpaid"})
        self.assertNotIn(self.appt.pk, [r["appointment"].pk for r in response.context["rows"]])


class AuditLabelTests(TestCase):
    def test_payment_object_with_details(self):
        self.assertEqual(object_label("Payment#12 service 1500.00 card"), "Платёж №12 (услуга, 1500.00, картой)")
        self.assertEqual(object_label("Appointment#3"), "Запись №3")

    def test_new_payment_actions_have_labels(self):
        for code in ("payment.unknown", "payment.refund_failed", "payment.resolve_paid", "payment.resolve_error"):
            self.assertNotEqual(action_label(code), code)
