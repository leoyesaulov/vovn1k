/*
 * Общие сценарии интерфейса «МедЛайн». Подключаются на всех страницах.
 * Проверки в браузере только помогают пользователю — сервер проверяет всё повторно.
 *
 * Поведение задаётся атрибутами в разметке:
 *   data-mask="phone"      — маска телефона +7 (XXX) XXX-XX-XX
 *   data-mask="card"       — номер карты: 16 цифр, пробелы через 4
 *   data-mask="expiry"     — срок действия ММ/ГГ
 *   data-mask="digits"     — только цифры (CVC)
 *   data-password          — у поля пароля появляется значок «глаз»
 *   data-match="id_поля"   — поле должно совпадать с указанным («Пароли не совпадают»)
 *   form[data-guard]       — кнопка submit неактивна, пока форма не заполнена верно
 *   textarea[maxlength][data-counter] — счётчик символов
 *   [data-confirm="текст"] — подтверждение перед отправкой формы / переходом
 *   [data-autosubmit]      — select отправляет форму при изменении
 */
(function () {
  "use strict";

  // --- Маски ввода -----------------------------------------------------------
  function digitsOnly(value) {
    return value.replace(/\D/g, "");
  }

  function formatPhone(value) {
    var d = digitsOnly(value);
    if (d.charAt(0) === "7" || d.charAt(0) === "8") d = d.slice(1);
    d = d.slice(0, 10);
    var out = "+7";
    if (d.length > 0) out += " (" + d.slice(0, 3);
    if (d.length >= 3) out += ")";
    if (d.length > 3) out += " " + d.slice(3, 6);
    if (d.length > 6) out += "-" + d.slice(6, 8);
    if (d.length > 8) out += "-" + d.slice(8, 10);
    return out;
  }

  var masks = {
    phone: function (input) {
      input.value = input.value ? formatPhone(input.value) : "";
      input.setAttribute("pattern", "\\+7 \\(\\d{3}\\) \\d{3}-\\d{2}-\\d{2}");
    },
    card: function (input) {
      input.value = digitsOnly(input.value).slice(0, 16).replace(/(\d{4})(?=\d)/g, "$1 ");
    },
    expiry: function (input) {
      var d = digitsOnly(input.value).slice(0, 4);
      input.value = d.length > 2 ? d.slice(0, 2) + "/" + d.slice(2) : d;
    },
    digits: function (input) {
      var max = parseInt(input.getAttribute("maxlength") || "0", 10);
      var d = digitsOnly(input.value);
      input.value = max ? d.slice(0, max) : d;
    },
  };

  document.addEventListener("input", function (event) {
    var input = event.target;
    var mask = input.getAttribute && input.getAttribute("data-mask");
    if (mask && masks[mask]) masks[mask](input);
  });

  document.querySelectorAll("[data-mask]").forEach(function (input) {
    var mask = masks[input.getAttribute("data-mask")];
    if (mask && input.value) mask(input);
  });

  // --- Показ пароля (значок «глаз») -------------------------------------------
  document.querySelectorAll("input[data-password]").forEach(function (input) {
    var wrap = document.createElement("div");
    wrap.className = "password-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    var button = document.createElement("button");
    button.type = "button";
    button.className = "password-toggle";
    button.setAttribute("aria-label", "Показать пароль");
    button.innerHTML = eyeIcon(false);
    button.addEventListener("click", function () {
      var hidden = input.type === "password";
      input.type = hidden ? "text" : "password";
      button.setAttribute("aria-label", hidden ? "Скрыть пароль" : "Показать пароль");
      button.innerHTML = eyeIcon(hidden);
    });
    wrap.appendChild(button);
  });

  function eyeIcon(open) {
    var slash = open ? "" : '<line x1="3" y1="3" x2="21" y2="21"/>';
    return '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">' +
      '<path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/>' + slash + "</svg>";
  }

  // --- Совпадение полей («Пароли не совпадают») ------------------------------
  document.querySelectorAll("input[data-match]").forEach(function (input) {
    var other = document.getElementById(input.getAttribute("data-match"));
    if (!other) return;
    var field = input.closest(".field");
    var note = document.createElement("div");
    note.className = "field__error";
    note.setAttribute("aria-live", "polite");
    note.hidden = true;
    (field || input.parentNode).appendChild(note);
    function check() {
      var mismatch = input.value !== "" && input.value !== other.value;
      input.setCustomValidity(mismatch ? "Пароли не совпадают" : "");
      note.textContent = "Пароли не совпадают";
      note.hidden = !mismatch;
      if (field) field.classList.toggle("field--invalid", mismatch);
    }
    input.addEventListener("input", check);
    other.addEventListener("input", check);
  });

  // --- Неактивная кнопка, пока форма заполнена неверно ------------------------
  document.querySelectorAll("form[data-guard]").forEach(function (form) {
    var buttons = form.querySelectorAll('button[type="submit"]:not([data-no-guard])');
    function update() {
      var ok = form.checkValidity();
      buttons.forEach(function (b) { b.disabled = !ok; });
    }
    form.addEventListener("input", update);
    form.addEventListener("change", update);
    update();
  });

  // --- Счётчик символов -------------------------------------------------------
  document.querySelectorAll("textarea[maxlength][data-counter]").forEach(function (area) {
    var counter = document.createElement("span");
    counter.className = "char-counter";
    // Счётчик «54 / 500» — под полем справа (макеты p07, p10, p14)
    counter.setAttribute("aria-live", "polite");
    area.insertAdjacentElement("afterend", counter);
    function update() { counter.textContent = area.value.length + " / " + area.getAttribute("maxlength"); }
    area.addEventListener("input", update);
    update();
  });

  // --- Подтверждение действий -------------------------------------------------
  document.addEventListener("submit", function (event) {
    var text = event.target.getAttribute("data-confirm");
    if (text && !window.confirm(text)) event.preventDefault();
  });
  document.addEventListener("click", function (event) {
    var link = event.target.closest && event.target.closest("a[data-confirm]");
    if (link && !window.confirm(link.getAttribute("data-confirm"))) event.preventDefault();
  });

  // --- Автоотправка фильтров --------------------------------------------------
  document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form && el.form.submit(); });
  });

  // --- Закрытие сообщений -----------------------------------------------------
  document.querySelectorAll("[data-dismiss]").forEach(function (button) {
    button.addEventListener("click", function () { button.closest(".alert").remove(); });
  });

  // --- Мобильное меню ---------------------------------------------------------
  var toggle = document.querySelector(".nav-toggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      var header = toggle.closest(".header");
      var open = header.classList.toggle("is-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  // --- Поиск врачей: список обновляется при вводе (ФТ-1) -----------------------
  var searchForm = document.getElementById("doctor-search");
  if (searchForm) {
    var list = document.getElementById("doctor-list");
    var timer = null;
    var refresh = function () {
      var params = new URLSearchParams(new FormData(searchForm));
      var url = searchForm.action + "?" + params.toString();
      fetch(url, { headers: { "X-Requested-With": "fetch" } })
        .then(function (r) { return r.text(); })
        .then(function (html) {
          list.innerHTML = html;
          window.history.replaceState(null, "", url);
        });
    };
    searchForm.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(refresh, 200);
    });
    searchForm.addEventListener("submit", function (event) {
      event.preventDefault();
      refresh();
    });
  }
})();
