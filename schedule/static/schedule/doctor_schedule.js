/*
 * «Расписание врача»: блок «Ваша запись» показывает выбранное время и цену услуги.
 * Выбор одного слота обеспечивают радиокнопки, неактивность кнопки «Записаться» —
 * атрибут data-guard формы (static/js/app.js). Сервер проверяет всё повторно.
 */
(function () {
  "use strict";
  var form = document.getElementById("schedule-form");
  if (!form) return;
  var timeOut = document.getElementById("summary-time");
  var priceOut = document.getElementById("summary-price");
  var service = document.getElementById("id_service");

  function updateTime() {
    var checked = form.querySelector('input[name="slot"]:checked');
    timeOut.textContent = checked ? checked.getAttribute("data-time") : "не выбрано";
  }

  function updatePrice() {
    if (!service || service.selectedIndex < 0) return;
    var option = service.options[service.selectedIndex];
    priceOut.textContent = option.getAttribute("data-price") || "—";
  }

  form.addEventListener("change", function (event) {
    if (event.target.name === "slot") updateTime();
    if (event.target === service) updatePrice();
  });
  updateTime();
  updatePrice();
})();
