/*
 * Зависимые списки формы записи (ЛР №3, табл. 1.5):
 *   «Врач» → список «Услуга» (только услуги этого врача);
 *   «Врач» + «Дата» → список «Время» (только свободное время дня).
 * Данные приходят в формате JSON с адреса data-options-url. Без JavaScript
 * те же списки обновляет кнопка «Показать услуги и свободное время».
 * Карточка «Сводка записи» (макет p07) обновляется сразу при выборе врача,
 * услуги, даты и времени.
 * Используется на страницах «Запись на приём» и «Изменение записи» (врач).
 */
(function () {
  "use strict";
  var form = document.querySelector("form[data-booking]");
  if (!form) return;

  var doctor = form.querySelector('select[name="doctor"]');
  var fixedDoctor = form.getAttribute("data-doctor");
  var service = form.querySelector('select[name="service"]');
  var date = form.querySelector('input[name="date"]');
  var slot = form.querySelector('select[name="slot"]');
  var hint = document.getElementById("dates-hint");
  var url = form.getAttribute("data-options-url");
  var current = {
    doctor: form.getAttribute("data-current-doctor") || fixedDoctor,
    slot: form.getAttribute("data-current-slot"),
    date: form.getAttribute("data-current-date"),
    time: form.getAttribute("data-current-time"),
  };
  var summary = {
    doctor: document.querySelector("[data-summary-doctor]"),
    service: document.querySelector("[data-summary-service]"),
    when: document.querySelector("[data-summary-when]"),
    price: document.querySelector("[data-summary-price]"),
  };
  var refreshBtn = form.querySelector(".refresh-btn");
  if (refreshBtn) refreshBtn.style.display = "none";

  function option(value, text, selected) {
    var o = document.createElement("option");
    o.value = value;
    o.textContent = text;
    if (selected) o.selected = true;
    return o;
  }

  function doctorId() {
    return doctor ? doctor.value : fixedDoctor;
  }

  function setDate(iso) {
    date.value = iso;
    load(false);
  }

  function renderDates(dates, hasSlots) {
    if (!hint) return;
    hint.innerHTML = "";
    if (hasSlots || !date.value || !dates.length) {
      hint.hidden = true;
      return;
    }
    hint.appendChild(document.createTextNode("На эту дату свободного времени нет. Ближайшие даты: "));
    dates.slice(0, 6).forEach(function (iso) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "btn btn--text btn--small";
      var p = iso.split("-");
      b.textContent = p[2] + "." + p[1];
      b.addEventListener("click", function () { setDate(iso); });
      hint.appendChild(b);
    });
    hint.hidden = false;
  }

  // --- Сводка записи -----------------------------------------------------------
  function selectedText(select) {
    if (!select || !select.value) return "";
    var o = select.options[select.selectedIndex];
    return o ? o.textContent : "";
  }

  function setSummary(el, text) {
    if (el) el.textContent = text || "—";
  }

  function updateSummary() {
    // «Смирнова А. В. — Терапевт» → «Смирнова А. В.»
    if (doctor) setSummary(summary.doctor, selectedText(doctor).split(" — ")[0]);
    if (service) {
      // «Первичный приём — 2 000 ₽» → услуга и стоимость
      var text = selectedText(service);
      var cut = text.lastIndexOf(" — ");
      setSummary(summary.service, cut >= 0 ? text.slice(0, cut) : text);
      setSummary(summary.price, cut >= 0 ? text.slice(cut + 3) : "");
    }
    var when = "";
    if (date.value) {
      var p = date.value.split("-");
      when = p.length === 3 ? p[2] + "." + p[1] + "." + p[0] : date.value;
      var time = selectedText(slot);
      if (time) when += ", " + time;
    }
    setSummary(summary.when, when);
  }

  var requestNo = 0;
  function load(updateServices) {
    var id = doctorId();
    var keepSlot = slot.value;
    var no = ++requestNo;
    if (!id) {
      if (service && updateServices) {
        service.innerHTML = "";
        service.appendChild(option("", "Сначала выберите врача", true));
      }
      slot.innerHTML = "";
      slot.appendChild(option("", "Выберите время", true));
      return;
    }
    var params = new URLSearchParams({ doctor: id, date: date.value || "" });
    slot.disabled = true;
    fetch(url + "?" + params.toString(), { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (no !== requestNo) return;
        if (service && updateServices) {
          var keepService = service.value;
          service.innerHTML = "";
          service.appendChild(option("", "Выберите услугу", !keepService));
          data.services.forEach(function (s) {
            service.appendChild(option(s.id, s.name + " — " + s.price, String(s.id) === keepService));
          });
        }
        var slots = data.slots.slice();
        // Текущее время изменяемой записи тоже можно оставить
        if (current.slot && String(current.doctor) === String(id) && current.date === date.value &&
            !slots.some(function (s) { return String(s.id) === current.slot; })) {
          slots.push({ id: current.slot, time: current.time });
          slots.sort(function (a, b) { return a.time < b.time ? -1 : 1; });
        }
        slot.innerHTML = "";
        slot.appendChild(option("", slots.length ? "Выберите время" : (date.value ? "Нет свободного времени" : "Сначала выберите дату"), true));
        slots.forEach(function (s) {
          slot.appendChild(option(s.id, s.time, String(s.id) === keepSlot));
        });
        renderDates(data.dates, slots.length > 0);
        updateSummary();
      })
      .catch(function () {
        if (refreshBtn) refreshBtn.style.display = "";
      })
      .finally(function () { slot.disabled = false; });
  }

  if (doctor) doctor.addEventListener("change", function () { load(true); updateSummary(); });
  if (service) service.addEventListener("change", updateSummary);
  slot.addEventListener("change", updateSummary);
  date.addEventListener("change", function () { load(false); updateSummary(); });

  // Подсказанное время после «Время уже занято»: выбрать его в списке без перезагрузки
  document.querySelectorAll("[data-pick]").forEach(function (button) {
    button.addEventListener("click", function (event) {
      var value = button.getAttribute("data-pick");
      if (!slot.querySelector('option[value="' + value + '"]')) return; // пусть сработает отправка формы
      event.preventDefault();
      slot.value = value;
      updateSummary();
      document.querySelectorAll("[data-pick]").forEach(function (b) {
        b.classList.toggle("slot--selected", b === button);
        b.setAttribute("aria-pressed", b === button ? "true" : "false");
      });
      var save = form.querySelector('button[name="save"]');
      if (save) save.focus();
    });
  });
})();
