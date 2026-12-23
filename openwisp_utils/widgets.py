from django import forms
from django.conf import settings
from django.contrib.admin.widgets import get_select2_language


class Select2Widget(forms.Select):
    """Renders a choice field as a select2 autocomplete field.

    The select2 assets and the ``admin-autocomplete`` theme shipped by
    ``django.contrib.admin`` are reused, so the field looks exactly like
    the autocomplete fields rendered for relations.
    """

    def build_attrs(self, base_attrs, extra_attrs=None):
        attrs = super().build_attrs(base_attrs, extra_attrs=extra_attrs)
        # The "admin-autocomplete" class is deliberately not reused here:
        # django's autocomplete.js initializes it with an AJAX data source
        # which is only available for relations, not for choice fields.
        attrs["class"] = f'{attrs.get("class", "")} openwisp-select2'.strip()
        attrs["data-theme"] = "admin-autocomplete"
        if i18n_name := get_select2_language():
            attrs["lang"] = i18n_name
        return attrs

    @property
    def media(self):
        extra = "" if settings.DEBUG else ".min"
        i18n_name = get_select2_language()
        i18n_file = (
            (f"admin/js/vendor/select2/i18n/{i18n_name}.js",) if i18n_name else ()
        )
        return forms.Media(
            js=(
                f"admin/js/vendor/jquery/jquery{extra}.js",
                f"admin/js/vendor/select2/select2.full{extra}.js",
                *i18n_file,
                "admin/js/jquery.init.js",
                "openwisp-utils/js/select2.js",
            ),
            css={
                "screen": (
                    f"admin/css/vendor/select2/select2{extra}.css",
                    "admin/css/autocomplete.css",
                ),
            },
        )
