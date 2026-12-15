# Security and correctness audit: changes and rationale

Date: 2026-12-15. Scope: the whole repository (Django apps, templates/JS, Docker deployment, docs section).

The audit found no IDOR or broken access control. Double booking was already prevented by a partial unique index plus row locks. Card data was never stored or logged, and prices always came from the database. Most of the problems were in two places:

- **deployment defaults**: a deploy that followed the README published a superuser password;
- **payment failure handling**: a bank timeout could charge a card twice, and an unexpected bank error could lose a payment record.

This document lists every change, why it was necessary, and where it is.

- Tests: 207 before, **330 after**, all passing (`DJANGO_DEBUG=1 python manage.py test`).
- Two new migrations: `accounts/0002_user_email_ci_unique`, `payments/0002_payment_gateway_id_alter_payment_status`.
- No new third-party dependencies.

---

## 1. Critical

### 1.1 Following the README deployed a superuser with a published password
- **What changed:**
  - `.env.example` now has `SEED_DEMO=0` and an empty `DEMO_PASSWORD`. An empty password is generated at random and printed once to `docker compose logs web`.
  - `seed_demo` refuses the sample password `Medline2026` when `DEBUG` is off.
  - The seeded clinic admin (`admin@medline.local`) is now a normal `role=admin` user without `/django-admin/` access.
  - A separate `sysadmin@medline.local` superuser is seeded for the system-administrator role.
- **Why:** before, `cp .env.example .env && docker compose up` ran `seed_demo` on every start and created `admin@medline.local` as a **superuser** with the password `Medline2026`, which the README printed. Anyone could open `/django-admin/` and read all patient data. Separately, the clinic-admin role and the system-administrator role were the same account, so the two roles were not actually separated.
- **Files:** `.env.example`, `catalog/management/commands/seed_demo.py`, `README.md`, `catalog/tests/test_seed.py`

### 1.2 A bank timeout could charge the card twice
- **What changed:**
  - `Payment` has a new status `UNKNOWN` ("Требует проверки"). `GatewayResult` has a new flag `uncertain`.
  - The bank client sorts failures into two groups:
    - definite (connection refused, DNS failure, explicit decline): money was not taken;
    - uncertain (timeout, dropped connection, 5xx, malformed body): money may have been taken.
  - On an uncertain result the payment is stored as UNKNOWN. The client is told *not* to pay again. The pay form keeps the **same operation id**, so pressing "Оплатить" again reuses the bank's idempotency key and cannot charge twice.
  - A payment with a *new* key, or a cash "mark paid", is refused while a payment of the same kind is UNKNOWN or still in flight.
- **Why:** before, a timeout was treated as a definite failure. The payment was marked ERROR, the user saw "деньги не списаны", and the form got a **new** idempotency key. If the bank had in fact captured the first attempt (a reply arriving after the 10 s timeout), the user's next click charged the card again. Only the second charge was recorded, and nothing pointed to the first.
- **Files:** `payments/models.py`, `payments/migrations/0002_…`, `payments/gateway/base.py`, `payments/gateway/bank.py`, `payments/gateway/stub.py` (test card `…0127` simulates a lost reply), `payments/services.py`, `payments/views.py`, `payments/templates/payments/pay.html`

### 1.3 An unexpected bank error lost the payment record
- **What changed:** `services.pay` now runs in three phases:
  1. A transaction with the checks and a PENDING row, then **commit**.
  2. The bank call outside any transaction, inside `try/except Exception`.
  3. A new transaction that stores the result. The user-facing error is raised only after it commits.

  `bank._post` also catches every exception and accepts only a JSON object as the body.
- **Why:** before, the bank call ran inside `transaction.atomic()`, and only `GatewayError` was caught, which the bank client never raised. `http.client.IncompleteRead`/`BadStatusLine` (not `OSError`) and a JSON body that wasn't an object (`AttributeError` on `.get`) escaped. The transaction rolled back the Payment row and the user got a 500, even though the money might have been taken. The appointment row also stayed locked for the whole HTTP call, up to 10 s.
- **Files:** `payments/services.py`, `payments/gateway/bank.py`

### 1.4 Refunds through the bank sent the wrong id
- **What changed:** the bank's own operation id is now stored in `Payment.gateway_id`. `refund()` uses it, falling back to `external_id` for rows created before the migration. Refund requests also send an `Idempotency-Key`. A failed refund is logged as `payment.refund_failed` in a way that survives the rollback.
- **Why:** `charge()` returned the bank's id, but `pay()` threw it away. `refund()` then called `/payments/<clinic key ml-…>/refund`, so every card refund in `PAYMENT_MODE=bank` failed or hit the wrong operation.
- **Files:** `payments/services.py`, `payments/gateway/bank.py`, `payments/admin.py`

### 1.5 No way to resolve an uncertain payment
- **What changed:**
  - New `services.resolve_unknown()` plus a view and URL (`payments:admin_resolve`, admin only, POST).
  - The "Записи и оплаты" payment menu has "Списание подтверждено / Не списано" buttons and a "Требует проверки" filter.
  - A payment stuck as PENDING for more than 10 minutes counts as needing a check too (`Payment.needs_check`). That covers a worker killed during the bank call.
  - While a payment needs checking, the appointment can't be cancelled and the kind can't be marked as paid in cash.
  - If the bank confirms a charge after the admin chose "Не списано", the row goes back to UNKNOWN.
- **Why:** without this step an UNKNOWN payment would have blocked its appointment forever. Cancelling an appointment whose payment result is unknown could also leave money taken with nothing paid for and no refund owed in the system.
- **Files:** `payments/services.py`, `payments/views.py`, `payments/urls.py`, `payments/models.py`, `appointments/templates/appointments/admin/list.html`, `appointments/views_admin.py`, `appointments/services.py`, `core/templatetags/ui.py`

---

## 2. Payments: other fixes
- **Card data in error reports and in the page.**
  - **What changed:**
    - `@sensitive_post_parameters("card_number","cvc","expiry","holder")` and `@never_cache` on the pay view;
    - `@sensitive_variables` on `charge`/`_post`;
    - after an error, card number and CVC are no longer put back into the form;
    - card fields have `autocomplete="off"`.
  - **Why:** a 500 in the payment path with `DEBUG=1`, or with any error reporter, showed the full card number and CVC from `request.POST` and the `payload` local. After a gateway error the full card number was written back into the HTML `value` attribute, and could stay in the browser cache.
  - **Files:** `payments/views.py`, `payments/gateway/bank.py`, `payments/templates/payments/pay.html`
- **Ignored refund result in the race path.**
  - **What changed:** when two payments of the same kind race, the duplicate charge is refunded and the refund result is checked. A failure leaves the payment UNKNOWN for the admin.
  - **Why:** before, the payment was marked REFUNDED and logged as refunded even if the bank declined the refund.
  - **Files:** `payments/services.py`
- **Card number check.**
  - **What changed:** `re.fullmatch(r"[0-9]{16}")` instead of `str.isdigit()`.
  - **Why:** `"²".isdigit()` is `True`, so such input reached the Luhn check, where `int()` raised a 500.
  - **Files:** `payments/forms.py`
- **Journal entries for payments.**
  - **What changed:**
    - the object text includes kind, amount and card/cash (shown as `Платёж №12 (услуга, 1500.00, картой)`);
    - new events: `payment.unknown`, `payment.refund_failed`, `payment.resolve_paid` and `payment.resolve_error`, each with a Russian label.
  - **Why:** the journal showed only `Payment#12`, so a card refund and a cash refund looked the same. A failed refund attempt left no trace.
  - **Files:** `payments/services.py`, `audit/labels.py`
- **Amount display.**
  - **What changed:** `rub` shows kopecks when the amount isn't whole ("1 500,50 ₽").
  - **Why:** `1500.50` was shown as "1 500 ₽" (rounded) while 150050 kopecks were charged.
  - **Files:** `core/templatetags/ui.py`
- **Payment status on the pay page.**
  - **What changed:** "Требует проверки" is computed from a fresh query.
  - **Why:** the page read payments prefetched *before* the attempt, so right after an uncertain charge it still said "Не оплачена". Found during browser testing.
  - **Files:** `payments/views.py`

## 3. Booking and schedule
- **Doctors could cancel paid appointments without a refund.**
  - **What changed:** `services.cancel` refuses any non-admin when the appointment is paid; before, only clients were refused. The doctor's list hides "Отменить" for paid rows and shows the reason.
  - **Why:** the slot was freed and rebooked while the payment stayed PAID. The money came back only if an admin happened to notice.
  - **Files:** `appointments/services.py`, `appointments/views.py`, `appointments/templates/appointments/doctor_list.html`
- **Changing the service on a paid appointment silently changed the price.**
  - **What changed:** changing the service while the service payment is PAID is refused for everyone, admin included: refund first.
  - **Why:** an admin could switch a 1 000 ₽ paid service to a 5 500 ₽ one. The appointment still said "Оплачена", the 4 500 ₽ difference could never be collected, and a later refund returned only 1 000 ₽.
  - **Files:** `appointments/services.py`
- **Saving an unchanged form marked the appointment "Изменена".**
  - **What changed:** status, save and audit entry happen only when the slot, service or comment actually changed.
  - **Why:** each no-op edit wrote a false "Изменена" status and a false journal entry.
  - **Files:** `appointments/services.py`
- **"Paid" meant three different things.**
  - **What changed:** `Appointment.is_paid` now means any PAID payment, and `is_service_paid` covers the service kind only. The labels, the "Удалить" button and the server checks all use the same definition.
  - **Why:** with only the visit paid, "Мои записи" showed "Не оплачена" but hid "Удалить", and the server refused the delete. The admin list said "paid".
  - **Files:** `appointments/models.py`, `appointments/services.py`, `appointments/views.py`, `appointments/views_admin.py`
- **A client could hold two appointments at the same time.**
  - **What changed:** `book`, `change` and `restore` refuse a second active appointment for the same client at the same start time. The client row is locked so two parallel requests can't both pass the check.
  - **Why:** one patient could block slots with two doctors at once.
  - **Files:** `appointments/services.py`
- **On PostgreSQL every booking also locked the doctor row.**
  - **What changed:** `select_for_update(of=("self",))`.
  - **Why:** `FOR UPDATE` together with `select_related("doctor")` locks the joined row as well. All bookings for one doctor, even for different slots, waited on each other and blocked edits to the doctor's profile.
  - **Files:** `appointments/services.py`
- **Admin slot list and doctor list.**
  - **What changed:** the slot list uses `bookable_slots()`. The doctor choices exclude deactivated doctors, except the doctor of the appointment being edited.
  - **Why:** the old cutoff, `now + 60 days`, hid the later part of the last day clients can book. Admins could also book patients with doctors who no longer work at the clinic.
  - **Files:** `appointments/views_admin.py`
- **Unicode digits caused 500s.**
  - **What changed:** the new `core.utils.parse_pk()` replaces every `isdigit()` + `int()` pair, in booking, options, the admin form and search, the schedule, the catalog and support.
  - **Why:** `?slot=²`, `?doctor=²`, `?specialty=²` and `?ticket=²` returned a 500.
  - **Files:** `core/utils.py`, `appointments/views.py`, `appointments/views_admin.py`, `appointments/forms.py`, `schedule/views.py`, `catalog/views.py`, `support/views.py`
- **Demo schedule gaps.**
  - **What changed:** `seed_demo` builds slots up to `horizon_date()` inclusive and skips times already in the past.
  - **Why:** right after seeding, the last bookable day had no slots, and slots earlier than now were created for today.
  - **Files:** `catalog/management/commands/seed_demo.py`

## 4. Accounts, authentication, settings
- **A case-variant e-mail broke login with a 500.**
  - **What changed:**
    - `User.clean()`/`save()` lowercase the e-mail.
    - Migration `accounts/0002` lowercases stored e-mails, then adds `UniqueConstraint(Lower("email"))`.
    - The login backend handles `MultipleObjectsReturned` like an unknown user.
  - **Why:** the Django admin could create both `IVAN@x.ru` and `ivan@x.ru`, because the unique constraint was case-sensitive. Then `get(email__iexact=…)` raised `MultipleObjectsReturned`, and both accounts were locked out with a 500.
  - **Files:** `accounts/models.py`, `accounts/backends.py`, `accounts/migrations/0002_user_email_ci_unique.py`
- **Phone numbers weren't normalized outside registration.**
  - **What changed:** the model normalizes and validates the phone, so `8…` and masked input become `+7XXXXXXXXXX`, and an empty phone becomes NULL.
  - **Why:** the admin could save `89990000001` next to an existing `+79990000001`, which duplicated the same real number. The user saved with `8…` could never log in by phone.
  - **Files:** `accounts/models.py`, `accounts/admin.py`
- **Creating a client in the Django admin returned a 500.**
  - **What changed:** `add_fieldsets` includes `consent_pd`, and `User.clean()` turns a missing consent into a form error.
  - **Why:** the add form had no consent field, so the `client_must_consent_pd` CHECK constraint raised an `IntegrityError`.
  - **Files:** `accounts/admin.py`, `accounts/models.py`
- **No brute-force protection on login.**
  - **What changed:**
    - 5 failures per login, or 20 per IP, within 15 minutes block further attempts. Blocked attempts are logged as `auth.login_throttled`.
    - The limits are counted from `AuditEvent` rows, so they hold across all gunicorn workers and need no cache or new dependency.
    - nginx adds `limit_req` (10 POST/min per IP) on `/accounts/login/`.
  - **Why:** passwords, including the admin's, could be guessed without any limit.
  - **Trade-off:** someone who knows a login can lock that account for 15 minutes.
  - **Files:** `accounts/throttle.py`, `accounts/forms.py`, `accounts/views.py`, `docker/nginx.conf`
- **Failed-login journal entries stored raw input.**
  - **What changed:** only a valid normalized e-mail or phone is stored; anything else is stored as "—".
  - **Why:** a password typed into the login field by mistake appeared in plain text in the journal, which every clinic admin can read.
  - **Files:** `accounts/views.py`, `accounts/throttle.py`, `audit/views.py`
- **Password policy.**
  - **What changed:** after the coursework rule (8–32 characters, a letter and a digit), Django's `CommonPasswordValidator` and `UserAttributeSimilarityValidator` now run too. Registration checks similarity against the e-mail and name.
  - **Why:** `Test1234`, `Password1` and similar passwords were accepted.
  - **Files:** `config/settings.py`, `accounts/forms.py`, tests
- **Weak SECRET_KEY accepted.**
  - **What changed:** when `DEBUG` is off, a missing key, `change-me`, `django-insecure*` or anything shorter than 50 characters stops startup. `DJANGO_ALLOW_INSECURE_KEY` is parsed as a boolean.
  - **Why:** the `.env.example` placeholder `change-me` ran in production, so session and password-reset tokens could be forged. `DJANGO_ALLOW_INSECURE_KEY=0` used to *enable* the hardcoded dev key, because any non-empty string counted as true.
  - **Files:** `config/settings.py`
- **Spoofable or invalid `X-Forwarded-For`.**
  - **What changed:** `audit.client_ip` checks the value with `ipaddress` and falls back to a valid `REMOTE_ADDR`, otherwise `None`.
  - **Why:** a header like `X-Forwarded-For: unknown` reached a `GenericIPAddressField` and returned a 500 on PostgreSQL, during login and registration.
  - **Files:** `audit/services.py`
- **The journal could be changed from code.**
  - **What changed:** `AuditEvent.save()` refuses updates and `delete()` raises.
  - **Why:** journal rows were read-only only in the Django admin. Any code path could rewrite or delete them.
  - **Files:** `audit/models.py`
- **SQLite "database is locked".**
  - **What changed:** in dev, SQLite uses `transaction_mode: IMMEDIATE`.
  - **Why:** `select_for_update` does nothing on SQLite. Deferred transactions that upgraded to writes failed with `SQLITE_BUSY` under concurrent booking, as 500s.
  - **Files:** `config/settings.py`

## 5. Support
- **Answering a closed ticket reopened it.**
  - **What changed:** `answer_ticket` refuses CLOSED tickets, the view shows a message, and the answer form is hidden for closed tickets.
  - **Why:** an admin "update answer" silently changed a ticket the client had closed back to "Отвечено".
  - **Files:** `support/services.py`, `support/views.py`, `support/templates/support/admin.html`

## 6. Deployment
- **Clients could set `X-Forwarded-Proto` themselves.**
  - **What changed:** nginx sends `$scheme` unless the request comes from an address in a `geo` allowlist of trusted proxies, empty by default. Proxy settings moved to server level.
  - **Why:** with `HTTPS=1`, anyone reaching nginx directly over plain HTTP could send `X-Forwarded-Proto: https`. Django then treated the request as secure and skipped the HTTPS redirect.
  - **Files:** `docker/nginx.conf`, `README.md`
- **Backups readable by everyone, and failures reported as success.**
  - **What changed:**
    - `umask 077`, and existing dumps are set to 600;
    - pg_dump → gzip → rename are each checked; `.last_success` is written on success;
    - leftover `*.part`/`*.sql` files are cleaned up;
    - `backup.sh now` exits non-zero on failure;
    - the `backup` service is unhealthy when the newest dump is older than 26 h.
  - **Why:** dumps of patient data and password hashes were created 0644. Inside `do_backup || true`, `set -e` doesn't apply, so a failed `gzip` still logged "создана копия" and could leave a truncated archive that looked valid. The container still showed as healthy.
  - **Files:** `docker/backup.sh`, `docker-compose.yml`
- **Every container received every secret.**
  - **What changed:** `db` and `backup` no longer use `env_file`. They get only their `POSTGRES_*`/`BACKUP_*`/`TZ` variables.
  - **Why:** the database and backup containers held `DJANGO_SECRET_KEY` and the bank token.
  - **Files:** `docker-compose.yml`
- **The healthcheck accepted any status below 500.**
  - **What changed:** the service is healthy only below 400.
  - **Why:** a `DisallowedHost` 400 counted as healthy.
  - **Files:** `docker/healthcheck.py`
- **Parallel migrations; old static files kept.**
  - **What changed:**
    - the entrypoint runs the new `migrate_locked` command (PostgreSQL advisory lock; plain `migrate` elsewhere);
    - `collectstatic --clear`.
  - **Why:** two web containers starting together ran migrations at the same time. Files from old versions stayed in the shared static volume forever.
  - **Files:** `docker/entrypoint.sh`, `core/management/commands/migrate_locked.py`
- **Stale CSS/JS after a deploy.**
  - **What changed:** static files send one `Cache-Control: public, no-cache` header, so browsers revalidate with ETag/Last-Modified.
  - **Why:** unhashed filenames were cached for a day, so users ran old JS against new templates. There were also two conflicting `Cache-Control` headers.
  - **Files:** `docker/nginx.conf`
- **Report HTML trusted completely.**
  - **What changed:**
    - `builder.sanitize_links()` turns any `href` that isn't http(s), mailto, `#…` or relative into `#`, after decoding entities and stripping whitespace;
    - `BUILDER_VERSION` is bumped so reports are rebuilt;
    - `/static/reports/` is served with `Content-Security-Policy: sandbox`.
  - **Why:** report HTML is rendered with `mark_safe`. mammoth escapes text but not link schemes, so a `javascript:` hyperlink in a .docx would run on the site. An SVG extracted from a .docx and opened directly could also run script on the site's origin.
  - **Files:** `docs_site/builder.py`, `docker/nginx.conf`
- **Unpinned dependencies.**
  - **What changed:** `mammoth>=1.11`, plus a `requirements.lock` constraints file that the Dockerfile uses.
  - **Why:** image rebuilds weren't reproducible. Older mammoth versions follow external file references in a .docx.
  - **Files:** `requirements.txt`, `requirements.lock`, `Dockerfile`

---

## Verification
- `DJANGO_DEBUG=1 python manage.py test`: **330 tests OK**. New test modules:
  - `payments/tests/test_reliability.py`, `payments/tests/test_unresolved.py`
  - `appointments/tests/test_integrity.py`
  - `accounts/tests/test_hardening.py`
  - `audit/tests/test_services.py`
  - `docs_site/tests/test_links.py`
  - extended seed, support and gateway tests
- `makemigrations --check`: no changes. `check --deploy` with `HTTPS=1 SECURE_SSL_REDIRECT=1` and a real key reports only W021 (HSTS preload, an opt-in decision).
- Startup with `DJANGO_SECRET_KEY=change-me` or `DJANGO_ALLOW_INSECURE_KEY=0` fails with a clear message; the Docker build path (`DJANGO_ALLOW_INSECURE_KEY=1`) still works.
- `sh -n` / `dash -n` pass on the shell scripts. `backup.sh now` was exercised with stub pg_dump/gzip: failures give exit 1 and leave no files, and success creates files with mode 600.
- Browser check on a throwaway database (stub gateway), all as expected:
  - payment with card `…0127` → "Требует проверки" with the same operation id kept and no card number echoed back;
  - a new attempt is blocked;
  - the admin "Требует проверки" filter shows the payment, and confirming it makes it PAID;
  - the journal shows `Платёж №2 (услуга, 2500.00, картой)`.
- **Not verified:**
  - `nginx -t` and `docker compose config`: neither nginx nor Docker is installed on the audit machine. The config needs nginx's realip module, which the official image includes.
  - Concurrency on real PostgreSQL. The tests run on SQLite, where `select_for_update` does nothing; the PostgreSQL behaviour was checked by reading the code.

## Upgrade notes for existing installations
1. Run `migrate`; the entrypoint does this automatically. `accounts/0002` lowercases stored e-mails. If two accounts differ only by letter case, the migration fails: merge or rename them first.
2. `admin@medline.local` created by an earlier `seed_demo` **stays a superuser**. Clear "Доступ к панели Django"/"Суперпользователь" on it by hand if needed; new installs use `sysadmin@medline.local`.
3. Check `.env`: a placeholder or short `DJANGO_SECRET_KEY` now stops startup when `DEBUG` is off. Use `SEED_DEMO=0` in production.
4. Behind an external TLS proxy, add its address to the `geo $medline_trusted_proxy` block in `docker/nginx.conf`; otherwise `X-Forwarded-Proto` from it is ignored. Publish nginx as `APP_PORT=127.0.0.1:8000`.
5. Card payments made before the upgrade have no `gateway_id`. Their refunds fall back to the clinic key, which is how refunds worked before.

## Not changed, and why
- **Registration says that an e-mail or phone is already registered**, which lets someone check whether an account exists. Hiding it properly needs e-mail or SMS verification, which the project doesn't have. Login and backend timing don't reveal this.
- **An uncertain payment is resolved by an admin, not automatically.** The bank protocol in `bank.py` has no status-lookup endpoint. Once the bank provides one, `resolve_unknown` can be called from a periodic job.
