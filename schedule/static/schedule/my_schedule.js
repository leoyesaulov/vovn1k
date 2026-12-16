/*
 * «Моё расписание» (макет p11; ЛР №3, табл. 1.9; руководство, операция 8).
 *  - ячейка меняет цвет: свободно (cell--free) / закрыто (cell--closed);
 *  - кнопка «Сохранить расписание» активна, только если есть изменения,
 *    при изменениях показан текст «Есть несохранённые изменения»;
 *  - занятая ячейка не закрывается (короткая подсказка при нажатии);
 *  - в списке «по» нет времени раньше или равного «с».
 * Без JavaScript страница тоже работает: ячейки — обычные флажки.
 */
(function () {
  "use strict";

  // --- Ячейки и несохранённые изменения --------------------------------------
  var form = document.getElementById("cells-form");
  var save = document.getElementById("save-schedule");
  var note = document.getElementById("unsaved-note");
  var dirty = false;
  if (form) {
    var boxes = Array.prototype.slice.call(form.querySelectorAll('input[name="open"]'));
    var initial = boxes.map(function (b) { return b.checked; });
    var refresh = function () {
      dirty = false;
      boxes.forEach(function (b, i) {
        var changed = b.checked !== initial[i];
        var cell = b.closest(".cell");
        cell.classList.toggle("cell--changed", changed);
        cell.classList.toggle("cell--free", b.checked);
        cell.classList.toggle("cell--closed", !b.checked);
        b.setAttribute("aria-label", b.getAttribute("aria-label").replace(/ — .*$/, "") +
          (b.checked ? " — открыт для записи" : " — закрыт"));
        if (changed) dirty = true;
      });
      save.disabled = !dirty;
      note.hidden = !dirty;
    };
    form.addEventListener("change", refresh);
    refresh();
    form.addEventListener("submit", function () { dirty = false; });

    form.querySelectorAll("[data-busy]").forEach(function (cell) {
      var hint = function () {
        cell.classList.remove("is-shaking");
        void cell.offsetWidth;
        cell.classList.add("is-shaking");
        note.hidden = false;
        note.textContent = "Занятую ячейку закрыть нельзя: на это время записан пациент.";
        setTimeout(function () {
          note.textContent = "Есть несохранённые изменения";
          note.hidden = !dirty;
        }, 2500);
      };
      cell.addEventListener("click", hint);
      cell.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); hint(); } });
    });
  }

  // Сетка прокручивается внутри карточки: сразу показываем первый час приёма
  var wrap = document.querySelector(".sched-wrap");
  if (wrap) {
    var rows = wrap.querySelectorAll("tbody tr");
    for (var r = 0; r < rows.length; r++) {
      if (rows[r].querySelector(".cell--free, .cell--busy")) {
        if (r > 0) wrap.scrollTop = rows[r].offsetTop - wrap.querySelector("thead").offsetHeight;
        break;
      }
    }
  }

  // Предупреждение при уходе со страницы с несохранёнными изменениями
  window.addEventListener("beforeunload", function (event) {
    if (dirty) { event.preventDefault(); event.returnValue = ""; }
  });
  var template = document.getElementById("template-form");
  if (template) {
    template.addEventListener("submit", function (event) {
      var text = template.getAttribute("data-template-confirm");
      if (dirty) text = "Несохранённые изменения в ячейках будут потеряны. " + text;
      if (!window.confirm(text)) {
        event.preventDefault();
        return;
      }
      dirty = false;
    });
  }

  // --- «по» позже «с» ----------------------------------------------------------
  var start = document.getElementById("tpl-start");
  var end = document.getElementById("tpl-end");
  if (start && end) {
    var sync = function () {
      var firstValid = null;
      Array.prototype.forEach.call(end.options, function (o) {
        var bad = o.value <= start.value;
        o.disabled = bad;
        o.hidden = bad;
        if (!bad && firstValid === null) firstValid = o;
      });
      if (end.value <= start.value && firstValid) end.value = firstValid.value;
    };
    start.addEventListener("change", sync);
    sync();
  }
})();
