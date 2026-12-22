"use strict";
django.jQuery(function ($) {
  function initSelect2(elements) {
    // The empty form of a formset is only a template for new rows:
    // initializing it would copy the select2 markup into every row
    // added afterwards.
    elements.not("[name*=__prefix__]").select2();
  }
  initSelect2($(".openwisp-select2"));
  document.addEventListener("formset:added", function (event) {
    initSelect2($(event.target).find(".openwisp-select2"));
  });
});
