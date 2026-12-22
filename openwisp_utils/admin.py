from django.contrib.admin import ModelAdmin, StackedInline
from django.core.checks import Error
from django.core.exceptions import FieldDoesNotExist, FieldError
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from openwisp_utils.widgets import Select2Widget


class TimeReadonlyAdminMixin(object):
    """A mixin that automatically flags `created` and `modified` as readonly."""

    def __init__(self, *args, **kwargs):
        self.readonly_fields += ("created", "modified")
        super().__init__(*args, **kwargs)


class BlockDeleteAllowCascadeMixin:
    """A mixin that allows cascade/bulk deletions while blocking single-row deletion in the change view."""

    def is_admin_cascade_delete_request(self, request):
        """Return True when another admin model is checking cascade deletion."""
        model = self.model
        opts = model._meta
        resolver_match = getattr(request, "resolver_match", None)
        url_name = getattr(resolver_match, "url_name", None)
        if not url_name:
            return False
        own_admin_urls = (
            f"{opts.app_label}_{opts.model_name}_delete",
            f"{opts.app_label}_{opts.model_name}_change",
            f"{opts.app_label}_{opts.model_name}_changelist",
        )
        if url_name in own_admin_urls:
            return False
        is_parent_delete = url_name.endswith("_delete")
        is_parent_bulk_delete = (
            url_name.endswith("_changelist")
            and getattr(request, "POST", {}).get("action") == "delete_selected"
        )
        return is_parent_delete or is_parent_bulk_delete

    def has_delete_permission(self, request, obj=None):
        # Django calls child admins during parent delete confirmations;
        # allow only those cascade checks to use normal delete permissions.
        if self.is_admin_cascade_delete_request(request):
            return super().has_delete_permission(request, obj)
        return False


class ReadOnlyAdmin(ModelAdmin):
    """Disables all editing capabilities."""

    exclude = tuple()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        exclude = self.exclude
        self.readonly_fields = [
            f.name for f in self.model._meta.fields if f.name not in exclude
        ]

    def get_actions(self, request, action_location=None):
        # for Django <= 6.0, which does not accept action_location
        kwargs = {"action_location": action_location} if action_location else {}
        actions = super().get_actions(request, **kwargs)
        if "delete_selected" in actions:  # pragma: no cover
            del actions["delete_selected"]
        return actions

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        if BlockDeleteAllowCascadeMixin.is_admin_cascade_delete_request(self, request):
            return super().has_delete_permission(request, obj)
        return False

    def save_model(self, request, obj, form, change):  # pragma: nocover
        pass

    def delete_model(self, request, obj):  # pragma: nocover
        pass

    def save_related(self, request, form, formsets, change):  # pragma: nocover
        pass

    def change_view(self, request, object_id, extra_context=None):
        extra_context = extra_context or {}
        extra_context["show_save_and_continue"] = False
        extra_context["show_save"] = False
        return super().change_view(request, object_id, extra_context=extra_context)


class AlwaysHasChangedMixin(object):
    def has_changed(self):
        """Returns true for new objects.

        This django-admin trick ensures the inline item is saved even if
        default values are unchanged (without this trick new objects won't
        be created unless users change the default values).
        """
        if self.instance._state.adding:
            return True
        return super().has_changed()


class CopyableFieldError(FieldError):
    pass


class CopyableFieldsAdmin(ModelAdmin):
    """Allows to set fields as read-only and easy to copy.

    Useful for auto-generated fields such as UUIDs, secret keys, tokens,
    etc.
    """

    copyable_fields = ()
    change_form_template = "admin/change_form.html"

    def _check_copyable_subset_fields(self, copyable_fields, fields):
        if not set(copyable_fields).issubset(fields):
            class_name = self.__class__.__name__
            raise CopyableFieldError(
                (
                    f"{copyable_fields} not in {class_name}.fields {fields}, "
                    f"Check copyable_fields attribute of class {class_name}."
                )
            )

    def get_fields(self, request, obj=None):
        fields = super(ModelAdmin, self).get_fields(request, obj)
        self._check_copyable_subset_fields(self.copyable_fields, fields)
        # We should exclude `copyable_fields` fields
        # when the object doesn't exist for example,
        # in the case of `add_view` because `copyable_fields`
        # can't be edited and are auto generated by the system
        if not obj:
            # Make sure field order remains the same when excluding `copyable_fields`
            return [field for field in fields if field not in self.copyable_fields]
        return fields

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = super(ModelAdmin, self).get_readonly_fields(request, obj)
        if not obj:
            return readonly_fields
        # If any `copyable_fields` are not included
        # in the `read-only` fields, then include them
        if not any(field in readonly_fields for field in self.copyable_fields):
            return tuple([*readonly_fields, *self.copyable_fields])
        return readonly_fields

    def add_view(self, request, form_url="", extra_context=None):
        extra_context = extra_context or {}
        extra_context["copyable_fields"] = []
        return super().add_view(
            request,
            form_url,
            extra_context=extra_context,
        )

    def change_view(self, request, object_id, form_url="", extra_context=None):
        extra_context = extra_context or {}
        extra_context["copyable_fields"] = list(self.copyable_fields)
        return super().change_view(
            request,
            object_id,
            form_url,
            extra_context=extra_context,
        )

    def uuid(self, obj):
        """Return the object's primary key (UUID).

        This default implementation allows subclasses to use
        copyable_fields = ("uuid",) without defining their own uuid()
        method when their model uses a UUID primary key.
        """
        return obj.pk

    uuid.short_description = _("UUID")

    class Media:
        js = ("admin/js/jquery.init.js", "openwisp-utils/js/copyable.js")


class ReceiveUrlAdmin(ModelAdmin):
    """Adds a receive_url field.

    The receive_url method will build the URL using the parameters:

    - receive_url_name
    - receive_url_object_arg
    - receive_url_object_arg
    """

    receive_url_querystring_arg = "key"
    receive_url_object_arg = "pk"
    receive_url_name = None
    receive_url_urlconf = None
    receive_url_baseurl = None

    def add_view(self, request, *args, **kwargs):
        self.request = request
        return super().add_view(request, *args, **kwargs)

    def change_view(self, request, *args, **kwargs):
        self.request = request
        return super().change_view(request, *args, **kwargs)

    def receive_url(self, obj):
        """:param obj: Object for which the url is generated"""
        if self.receive_url_name is None:
            raise ValueError("receive_url_name is not set up")
        reverse_kwargs = {}
        if self.receive_url_object_arg:
            reverse_kwargs = {
                self.receive_url_object_arg: getattr(obj, self.receive_url_object_arg)
            }
        receive_path = reverse(
            self.receive_url_name,
            urlconf=self.receive_url_urlconf,
            kwargs=reverse_kwargs,
        )
        baseurl = self.receive_url_baseurl
        if not baseurl:
            baseurl = "{0}://{1}".format(self.request.scheme, self.request.get_host())
        if self.receive_url_querystring_arg:
            url = "{0}{1}?{2}={3}".format(
                baseurl,
                receive_path,
                self.receive_url_querystring_arg,
                getattr(obj, self.receive_url_querystring_arg),
            )
        return url

    class Media:
        js = ("admin/js/jquery.init.js", "openwisp-utils/js/receive_url.js")

    receive_url.short_description = _("URL")


class Select2AdminMixin:
    """Renders the choice fields listed in `select2_fields` as select2 fields.

    Works on both `ModelAdmin` and inline classes.
    """

    select2_fields = ()

    def check(self, **kwargs):
        return [*super().check(**kwargs), *self._check_select2_fields()]

    def _check_select2_fields(self):
        """Ensure `select2_fields` only refers to existing choice fields.

        Applying the widget to a field without choices would render a
        plain text input as an empty select2 field, silently dropping the
        value of the field from the form.
        """
        errors = []
        for field_name in self.select2_fields:
            try:
                field = self.model._meta.get_field(field_name)
            except FieldDoesNotExist:
                errors.append(
                    Error(
                        f"The value of 'select2_fields' refers to '{field_name}', "
                        f"which is not a field of '{self.model._meta.label}'.",
                        obj=self.__class__,
                        id="openwisp_utils.E001",
                    )
                )
                continue
            if not field.choices:
                errors.append(
                    Error(
                        f"The value of 'select2_fields' refers to '{field_name}', "
                        "which is not a field with choices.",
                        hint=(
                            "'select2_fields' can only be used on fields which"
                            " define 'choices'."
                        ),
                        obj=self.__class__,
                        id="openwisp_utils.E002",
                    )
                )
        return errors

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name in self.select2_fields:
            kwargs["widget"] = Select2Widget
        return super().formfield_for_choice_field(db_field, request, **kwargs)


class HelpTextStackedInline(StackedInline):
    help_text = None
    template = "admin/edit_inline/help_text_stacked.html"

    class Media:
        css = {"all": ["admin/css/help-text-stacked.css"]}

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        formset.help_text = self.help_text
        return formset
