/*
 * Страница «Оплата» (ЛР №3, табл. 1.7; ЛР №4, TC-06).
 *
 *  - номер карты: маска 16 цифр с пробелами (data-mask="card" из app.js) + проверка Луна;
 *  - срок действия: собственная маска ММ/ГГ; ввод ММ/ГГГГ автоматически приводится к ММ/ГГ
 *    (доработка по итогам юзабилити-тестирования, ЛР №6); истёкший срок — ошибка рядом с полем;
 *  - сумма и надпись на кнопке меняются при выборе «Услуга / Приём»;
 *  - способ оплаты «СБП»: поля карты скрываются и отключаются (не проверяются и не отправляются),
 *    показывается блок с QR-кодом; без JS видны оба блока, способ определяет сервер;
 *  - после нажатия «Оплатить» кнопка блокируется, чтобы исключить повторную отправку.
 * Все проверки повторяются на сервере.
 */
(function () {
  "use strict";

  var form = document.getElementById("pay-form");
  if (!form) return;

  var HINT = "Формат ММ/ГГ, например 12/30";
  var card = form.querySelector("[data-card]");
  var expiry = form.querySelector("[data-expiry]");
  var cvc = form.querySelector("[data-cvc]");
  var cardBlock = form.querySelector("[data-pay-card]");
  var sbpBlock = form.querySelector("[data-pay-sbp]");
  var touched = {};

  function digits(value) { return (value || "").replace(/\D/g, ""); }

  function luhn(number) {
    var sum = 0;
    for (var i = 0; i < number.length; i++) {
      var d = parseInt(number.charAt(number.length - 1 - i), 10);
      if (i % 2 === 1) { d *= 2; if (d > 9) d -= 9; }
      sum += d;
    }
    return sum % 10 === 0;
  }

  // Маска срока: «1230» → «12/30», «122030» или «12/2030» → «12/30»
  function formatExpiry(value) {
    var d = digits(value);
    if (d.length === 6 && d.slice(2, 4) === "20") d = d.slice(0, 2) + d.slice(4);
    d = d.slice(0, 6);
    if (d.length <= 2) return d;
    if (d.length <= 4) return d.slice(0, 2) + "/" + d.slice(2);
    return d.slice(0, 2) + "/" + d.slice(2); // ещё вводится год из 4 цифр
  }

  function checkCard() {
    var d = digits(card.value);
    if (!d) return "Введите номер карты";
    if (d.length !== 16) return "Номер карты должен содержать 16 цифр";
    if (!luhn(d)) return "Неверный номер карты — проверьте цифры";
    return "";
  }

  function checkExpiry() {
    var m = /^(\d{2})\/(\d{2}|\d{4})$/.exec(expiry.value);
    if (!expiry.value) return "Введите срок действия. " + HINT;
    if (!m) return "Неверный срок действия. " + HINT;
    var month = parseInt(m[1], 10);
    var year = m[2].length === 4 ? parseInt(m[2], 10) : 2000 + parseInt(m[2], 10);
    if (month < 1 || month > 12) return "Месяц должен быть от 01 до 12. " + HINT;
    var now = new Date();
    if (year * 12 + month < now.getFullYear() * 12 + now.getMonth() + 1) return "Срок действия карты истёк. " + HINT;
    if (year > now.getFullYear() + 20) return "Неверный год срока действия. " + HINT;
    return "";
  }

  function checkCvc() {
    return /^\d{3}$/.test(cvc.value) ? "" : "CVC — 3 цифры на обороте карты";
  }

  // Текст ошибки рядом с полем (заменяет ошибку, пришедшую с сервера)
  function show(input, message, visible) {
    input.setCustomValidity(message);
    var field = input.closest(".field");
    if (!field) return;
    field.querySelectorAll(".field__error").forEach(function (el) { el.remove(); });
    var invalid = Boolean(message) && visible;
    field.classList.toggle("field--invalid", invalid);
    input.setAttribute("aria-invalid", invalid ? "true" : "false");
    if (invalid) {
      var note = document.createElement("div");
      note.className = "field__error";
      note.id = input.id + "_error";
      note.setAttribute("role", "alert");
      note.textContent = message;
      field.appendChild(note);
      input.setAttribute("aria-describedby", note.id);
    } else {
      input.removeAttribute("aria-describedby");
    }
  }

  function validate() {
    var c = checkCard();
    show(card, c, touched.card || digits(card.value).length >= 16);
    var e = checkExpiry();
    show(expiry, e, touched.expiry || digits(expiry.value).length >= 4);
    var v = checkCvc();
    show(cvc, v, touched.cvc && cvc.value !== "");
  }

  function refreshGuard() {
    // Сообщаем обработчику data-guard из app.js, что состояние полей изменилось
    form.dispatchEvent(new Event("change"));
  }

  // Обработчик на document срабатывает после маски app.js (она тоже на document и подключена раньше)
  document.addEventListener("input", function (event) {
    if (!form.contains(event.target)) return;
    if (event.target === expiry) {
      var formatted = formatExpiry(expiry.value);
      if (formatted !== expiry.value) expiry.value = formatted;
    }
    if (event.target === card || event.target === expiry || event.target === cvc) {
      validate();
      refreshGuard();
    }
  });

  [["card", card], ["expiry", expiry], ["cvc", cvc]].forEach(function (pair) {
    pair[1].addEventListener("blur", function () {
      if (pair[1].value) touched[pair[0]] = true;
      validate();
      refreshGuard();
    });
  });

  // Сумма и надпись на кнопке зависят от выбора «Услуга / Приём»
  form.querySelectorAll('input[name="kind"]').forEach(function (radio) {
    radio.addEventListener("change", function () {
      var sum = radio.getAttribute("data-amount");
      form.querySelectorAll("[data-sum]").forEach(function (el) { el.textContent = sum; });
    });
  });

  // Способ оплаты: «Банковская карта» — поля карты, «СБП» — QR-код
  function applyMethod() {
    var checked = form.querySelector('input[name="method"]:checked');
    var sbp = Boolean(checked) && checked.value === "sbp";
    if (cardBlock) {
      cardBlock.hidden = sbp;
      cardBlock.querySelectorAll("input, button").forEach(function (el) { el.disabled = sbp; });
    }
    if (sbpBlock) sbpBlock.hidden = !sbp;
    refreshGuard();
  }
  form.querySelectorAll('input[name="method"]').forEach(function (radio) {
    radio.addEventListener("change", applyMethod);
  });

  // Блокировка повторной отправки (сервер дополнительно защищён идентификатором операции)
  form.addEventListener("submit", function (event) {
    if (event.defaultPrevented) return;
    var button = form.querySelector("[data-once]");
    if (form.dataset.sent) { event.preventDefault(); return; }
    form.dataset.sent = "1";
    if (button) {
      setTimeout(function () {
        button.disabled = true;
        button.textContent = "Выполняется оплата…";
      }, 0);
    }
  });

  // Начальное состояние: введённые ранее значения проверяются сразу (после ошибки сервера)
  if (expiry.value) expiry.value = formatExpiry(expiry.value);
  if (card.value) touched.card = true;
  if (expiry.value) touched.expiry = true;
  card.setCustomValidity(checkCard());
  expiry.setCustomValidity(checkExpiry());
  cvc.setCustomValidity(checkCvc());
  applyMethod();
})();
