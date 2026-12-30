"use strict";
django.jQuery(document).ready(function () {
  // unbinding default event handlers of admin_auto_filters
  django.jQuery("#changelist-filter select, #grp-filters select").off("change");
  django.jQuery("#changelist-filter select, #grp-filters select").off("clear");

  function setAllPlaceholder(target) {
    var selection = django.jQuery(target).closest(".select2-selection"),
      allPlaceholder = gettext("All");
    selection
      .find(".select2-selection__rendered")
      .addClass("select2-selection__placeholder")
      .attr("title", allPlaceholder)
      .text(allPlaceholder);
  }

  function initSelect2NullOption() {
    // If the "null" option is selected for an autocomplete filter,
    // then the Django filter does not render option for the "null" option.
    // This function adds the "null" option and selects it depending
    // on the window.location.search (querystring).
    var searchHash = search_to_hash(),
      nullParam;
    django
      .jQuery(".admin-autocomplete.select2-hidden-accessible")
      .each(function (index, el) {
        el = django.jQuery(el);
        nullParam = el.attr("name") + "__isnull";
        if (searchHash[nullParam] !== undefined) {
          el.append(new Option(el.data("empty-label"), "null", false, false));
          el.val("null");
          el.trigger("change");
        }
      });
  }

  function syncAllOption(target) {
    var filter = django.jQuery(target),
      results = django
        .jQuery(".select2-container--open.ow-auto-filter-positioned")
        .find(".select2-results__options"),
      allOption,
      isAllSelected = !filter.val();
    if (!results.length) {
      return;
    }
    allOption = results.children(".ow-auto-filter-all-option");
    if (!allOption.length) {
      allOption = django.jQuery("<li>", {
        class: "select2-results__option ow-auto-filter-all-option",
        role: "option",
        text: gettext("All"),
      });
      allOption.data("data", {
        id: "",
        text: gettext("All"),
        element: filter.find('option[value=""]').first()[0],
        isAll: true,
      });
      results.prepend(allOption);
    }
    allOption.attr("aria-selected", isAllSelected);
    allOption.toggleClass("select2-results__option--highlighted", isAllSelected);
    if (isAllSelected) {
      results
        .children(".select2-results__option")
        .not(allOption)
        .removeClass("select2-results__option--highlighted");
    }
  }

  function observeAllOption(target) {
    var filter = django.jQuery(target),
      dropdown = django
        .jQuery(".select2-container--open.ow-auto-filter-positioned")
        .last()[0],
      observer;
    if (!dropdown) {
      return;
    }
    disconnectAllOptionObserver(target);
    syncAllOption(target);
    observer = new MutationObserver(function () {
      syncAllOption(target);
    });
    observer.observe(dropdown, { childList: true, subtree: true });
    filter.data("ow-auto-filter-all-observer", observer);
  }

  function disconnectAllOptionObserver(target) {
    var observer = django.jQuery(target).data("ow-auto-filter-all-observer");
    if (observer) {
      observer.disconnect();
      django.jQuery(target).removeData("ow-auto-filter-all-observer");
    }
  }

  setAllPlaceholder(".auto-filter .select2-selection");
  initSelect2NullOption();

  django.jQuery(".auto-filter").on("select2:open", function (event) {
    var filter = django.jQuery(event.target),
      optionsContainer = filter
        .closest(".auto-filter")
        .find(".auto-filter-choices");
    django.jQuery(optionsContainer).css("min-height", "14.75rem");
    window.requestAnimationFrame(function () {
      var dropDownContainer = django
          .jQuery(".select2-container--open")
          .has(".select2-dropdown")
          .last(),
        selection = filter
          .closest(".auto-filter")
          .find(".select2-selection")[0],
        selectionRect = selection && selection.getBoundingClientRect();
      if (!dropDownContainer.length || !selectionRect) {
        return;
      }
      dropDownContainer.removeAttr("style");
      dropDownContainer
        .addClass("ow-auto-filter-positioned")
        .css({
          top: `${selectionRect.bottom}px`,
          left: `${selectionRect.left}px`,
        });
      if (!filter.val()) {
        setAllPlaceholder(selection);
      }
      observeAllOption(event.target);
    });
  });

  django.jQuery(".auto-filter").on("select2:close", function (event) {
    django.jQuery(".auto-filter-choices").css("min-height", "");
    django.jQuery(".ow-auto-filter-positioned").removeClass(
      "ow-auto-filter-positioned",
    );
    disconnectAllOptionObserver(event.target);
  });

  function applyFilter(target) {
    var applyFilterButton = django.jQuery("#ow-apply-filter"),
      filterElement = django.jQuery(target),
      filterContainer = filterElement.closest(".auto-filter"),
      val = filterElement.val() || "",
      param = filterElement.attr("name"),
      class_name = filterElement.attr("class"),
      nullParam = param + "__isnull",
      queryString = search_to_hash();
    // Use the "null" querystring if user chose to filter
    // for "null" values.
    if (val === "") {
      delete queryString[param];
      delete queryString[nullParam];
    } else if (val === "null") {
      delete queryString[param];
      queryString[nullParam] = ["true"];
    } else {
      delete queryString[nullParam];
      queryString[param] = [val];
    }
    var filterQuery = hash_to_search(queryString);
    if (!applyFilterButton.length) {
      if (class_name.includes("admin-autocomplete")) {
        window.location.search = filterQuery;
      }
    } else {
      filterContainer.find(".filter-options").remove();
      filterContainer.append(
        `<div class="filter-options">
          <a class="selected" href="${filterQuery}"></a>
        </div>`,
      );
    }
  }

  django.jQuery(".auto-filter").on("select2:select", function (event) {
    applyFilter(event.target);
    if (event.params.data && event.params.data.isAll) {
      window.requestAnimationFrame(function () {
        var filter = django.jQuery(event.target);
        if (!filter.val()) {
          setAllPlaceholder(filter.parent().find(".select2-selection"));
        }
      });
    }
  });

  django.jQuery(".auto-filter").on("select2:clear", function (event) {
    applyFilter(event.target);
    // execute this after internal select2 events complete
    Promise.resolve().then(function () {
      setAllPlaceholder(
        django.jQuery(event.target).parent().find(".select2-selection"),
      );
    });
  });
});
