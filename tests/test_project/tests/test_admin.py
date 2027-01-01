from unittest.mock import MagicMock, patch

from django.contrib import admin
from django.contrib.admin import SimpleListFilter
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.test import TestCase
from django.urls import reverse
from django.utils.timezone import now, timedelta
from freezegun import freeze_time
from openwisp_utils.admin import (
    CopyableFieldError,
    CopyableFieldsAdmin,
    ReadOnlyAdmin,
    Select2AdminMixin,
)
from openwisp_utils.admin_theme import settings as admin_theme_settings
from openwisp_utils.admin_theme.apps import OpenWispAdminThemeConfig, _staticfy
from openwisp_utils.admin_theme.checks import admin_theme_settings_checks
from openwisp_utils.admin_theme.filters import (
    AutocompleteFilter,
    InputFilter,
    SimpleInputFilter,
    SubFilterMixin,
)
from openwisp_utils.widgets import Select2Widget

from ..admin import BookAdmin, CreatedSubFilter, ProjectAdmin, ShelfAdmin
from ..models import (
    Book,
    Operator,
    OrganizationRadiusSettings,
    Project,
    RadiusAccounting,
    Shelf,
)
from . import AdminTestMixin, CreateMixin

User = get_user_model()


class TestAdmin(AdminTestMixin, CreateMixin, TestCase):
    TEST_KEY = "w1gwJxKaHcamUw62TQIPgYchwLKn3AA0"
    accounting_model = RadiusAccounting
    org_radius_settings_model = OrganizationRadiusSettings
    shelf_model = Shelf
    book_model = Book

    def test_radiusaccounting_change(self):
        options = dict(username="bobby", session_id="1")
        obj = self._create_radius_accounting(**options)
        response = self.client.get(
            reverse("admin:test_project_radiusaccounting_change", args=[obj.pk])
        )
        self.assertContains(response, "ok")
        self.assertNotContains(response, "errors")

    def test_radiusaccounting_changelist(self):
        url = reverse("admin:test_project_radiusaccounting_changelist")
        response = self.client.get(url)
        self.assertNotContains(response, "Add accounting")

    def test_alwayshaschangedmixin(self):
        project_query = Project.objects.filter(name="test")
        operator_query = Operator.objects.filter(first_name="test")
        self.assertEqual(project_query.count(), 0)
        self.assertEqual(operator_query.count(), 0)
        params = {
            "name": "test",
            "key": self.TEST_KEY,
            "operator_set-TOTAL_FORMS": 1,
            "operator_set-INITIAL_FORMS": 0,
            "operator_set-MIN_NUM_FORMS": 0,
            "operator_set-MAX_NUM_FORMS": 1000,
            "operator_set-0-first_name": "test",
            "operator_set-0-last_name": "test",
            "operator_set-0-project": "",
            "operator_set-0-id": "",
        }
        url = reverse("admin:test_project_project_add")
        r = self.client.post(url, params, follow=True)
        self.assertNotContains(r, "error")
        self.assertEqual(project_query.count(), 1)
        self.assertEqual(operator_query.count(), 1)
        project = project_query.first()
        operator = operator_query.first()
        self.assertEqual(project.name, params["name"])
        self.assertEqual(operator.first_name, "test")
        self.assertEqual(operator.last_name, "test")

        change_params = {
            "name": "test",
            "key": self.TEST_KEY,
            "operator_set-TOTAL_FORMS": 1,
            "operator_set-INITIAL_FORMS": 1,
            "operator_set-MIN_NUM_FORMS": 0,
            "operator_set-MAX_NUM_FORMS": 1000,
            "operator_set-0-first_name": "test2",
            "operator_set-0-last_name": "test2",
            "operator_set-0-id": operator.id,
        }
        change_url = reverse("admin:test_project_project_change", args=[project.pk])
        self.client.post(change_url, change_params)
        self.assertContains(self.client.get(change_url), 'value="test2"')

    def test_custom_admin_site(self):
        url = reverse("admin:password_change_done")
        response = self.client.get(url)
        content = "Custom attribute in CustomAdminSite is working."
        # Check if CustomAdminSite worked
        self.assertContains(response, content)

    def test_timereadonlyadminmixin(self):
        url = reverse("admin:test_project_shelf_add")
        response = self.client.get(url)
        self.assertContains(response, "readonly")

    def test_readonlyadmin_exclude(self):
        class TestReadOnlyAdmin(ReadOnlyAdmin):
            exclude = ["id"]

        modeladmin = TestReadOnlyAdmin(RadiusAccounting, AdminSite)
        self.assertEqual(
            modeladmin.readonly_fields,
            ["session_id", "username", "start_time", "stop_time"],
        )

    def test_readonlyadmin_fields(self):
        class TestReadOnlyAdmin(ReadOnlyAdmin):
            pass

        modeladmin = TestReadOnlyAdmin(RadiusAccounting, AdminSite)
        self.assertEqual(
            modeladmin.readonly_fields,
            ["id", "session_id", "username", "start_time", "stop_time"],
        )

    def test_readonlyadmin_has_delete_permission(self):
        modeladmin = ReadOnlyAdmin(RadiusAccounting, AdminSite())
        # The Django test client keeps the resolved request on the response;
        # these assertions call the admin permission method directly.

        with self.subTest("changelist URL returns False"):
            request = self.client.get(
                reverse("admin:test_project_radiusaccounting_changelist")
            ).wsgi_request
            self.assertFalse(modeladmin.has_delete_permission(request))

        with self.subTest("change URL returns False"):
            obj = self._create_radius_accounting(username="test", session_id="1")
            request = self.client.get(
                reverse("admin:test_project_radiusaccounting_change", args=[obj.pk])
            ).wsgi_request
            self.assertFalse(modeladmin.has_delete_permission(request))

        with self.subTest("delete URL returns False"):
            obj = self._create_radius_accounting(username="delete-test", session_id="2")
            request = self.client.get(
                reverse("admin:test_project_radiusaccounting_delete", args=[obj.pk])
            ).wsgi_request
            self.assertFalse(modeladmin.has_delete_permission(request))

        with self.subTest("cascade delete from parent delete URL returns True"):
            request = self.client.get(
                reverse("admin:test_project_radiusaccounting_changelist")
            ).wsgi_request
            mock_resolver = MagicMock()
            mock_resolver.url_name = "test_project_project_delete"
            request.resolver_match = mock_resolver
            self.assertTrue(modeladmin.has_delete_permission(request))

        with self.subTest("parent bulk delete returns True"):
            request = self.client.post(
                reverse("admin:test_project_project_changelist"),
                data={"action": "delete_selected"},
            ).wsgi_request
            self.assertTrue(modeladmin.has_delete_permission(request))

        with self.subTest("unrelated admin URL returns False"):
            request = self.client.get(reverse("admin:index")).wsgi_request
            self.assertFalse(modeladmin.has_delete_permission(request))

        with self.subTest("no resolver_match returns False"):
            request = self.client.get(
                reverse("admin:test_project_radiusaccounting_changelist")
            ).wsgi_request
            request.resolver_match = None
            self.assertFalse(modeladmin.has_delete_permission(request))

        with self.subTest("cascade delete without child permission returns False"):
            user = User.objects.create(
                username="readonly-staff",
                password="pass",
                is_staff=True,
                is_superuser=False,
            )
            self.client.force_login(user)
            request = self.client.get(reverse("admin:index")).wsgi_request
            mock_resolver = MagicMock()
            mock_resolver.url_name = "test_project_project_delete"
            request.resolver_match = mock_resolver
            self.assertFalse(modeladmin.has_delete_permission(request))

    def test_readonlyadmin_preserves_mro_for_delete_permission_overrides(self):
        class BaseAdmin(admin.ModelAdmin):
            pass

        class DeletableReadOnlyAdmin(ReadOnlyAdmin, BaseAdmin):
            def has_delete_permission(self, request, obj=None):
                return super(ReadOnlyAdmin, self).has_delete_permission(request, obj)

        modeladmin = DeletableReadOnlyAdmin(RadiusAccounting, AdminSite())
        obj = self._create_radius_accounting(username="deletable", session_id="3")
        request = self.client.get(
            reverse("admin:test_project_radiusaccounting_delete", args=[obj.pk])
        ).wsgi_request
        self.assertTrue(modeladmin.has_delete_permission(request, obj))

    def test_readonlyadmin_allows_parent_cascade_delete(self):
        original_admin = admin.site._registry[Operator].__class__
        admin.site.unregister(Operator)
        admin.site.register(Operator, ReadOnlyAdmin)
        try:
            project = Project.objects.create(name="test-parent-delete")
            operator = Operator.objects.create(
                first_name="Jane", last_name="Doe", project=project
            )
            path = reverse("admin:test_project_project_delete", args=[project.pk])
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(
                response, "your account doesn't have permission to delete"
            )
            response = self.client.post(path, data={"post": "yes"}, follow=True)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(Project.objects.filter(pk=project.pk).exists())
            self.assertFalse(Operator.objects.filter(pk=operator.pk).exists())
        finally:
            admin.site.unregister(Operator)
            admin.site.register(Operator, original_admin)

    def test_context_processor(self):
        url = reverse("admin:index")
        response = self.client.get(url)
        self.assertContains(response, '<span class="shelf icon">')

    def test_superuser_always_sees_menu_items(self):
        url = reverse("admin:index")
        r = self.client.get(url)
        self.assertContains(r, '<span class="shelf icon">')

    def test_operator_with_perm_can_see_menu_item(self):
        user = User.objects.create(
            username="operator",
            password="pass",
            email="email@email",
            is_staff=True,
            is_superuser=False,
        )
        permission = Permission.objects.filter(codename__endswith="shelf")
        user.user_permissions.add(*permission)
        user.refresh_from_db()
        self.client.force_login(user)
        url = reverse("admin:index")
        r = self.client.get(url)
        self.assertContains(r, '<span class="shelf icon">')

    def test_operator_without_perm_cant_see_menu_item(self):
        user = User.objects.create(
            username="operator",
            password="pass",
            email="email@email",
            is_staff=True,
            is_superuser=False,
        )
        self.client.force_login(user)
        url = reverse("admin:index")
        r = self.client.get(url)
        self.assertNotContains(r, '<span class="shelf icon">')

    def test_menu_items_visibility(self):
        with self.subTest("Test menu items are visible when user is logged in"):
            url = reverse("admin:index")
            response = self.client.get(url)
            self.assertContains(response, 'class="nav"')

        with self.subTest("Test menu items are not visible when user is not logged in"):
            self.client.logout()
            response = self.client.get("/admin/login/")
            self.assertNotContains(response, 'id="nav"')

    def test_menu_on_non_admin_page(self):
        url = reverse("menu-test-view")
        with self.subTest("Test menu visibility when user is a staff"):
            user = User.objects.create(
                username="tester",
                password="pass",
                email="email@email",
                is_staff=True,
                is_superuser=False,
            )
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertContains(response, 'class="nav"')
            self.assertContains(
                response, "<strong>Does user has staff privileges?:</strong> True"
            )
            self.client.logout()

        with self.subTest("Test menu visibility when user is not staff"):
            # Test with non staff user
            user = User.objects.create(
                username="tester2",
                password="pass",
                email="email@email",
                is_staff=False,
                is_superuser=False,
            )
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertNotContains(response, 'class="nav"')
            self.assertContains(
                response, "<strong>Does user has staff privileges?:</strong> False"
            )

    def test_uuid_field_in_change(self):
        p = Project.objects.create(name="test-project")
        path = reverse("admin:test_project_project_change", args=[p.pk])
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "field-uuid")

    def test_uuid_field_in_add(self):
        path = reverse("admin:test_project_project_add")
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "field-uuid")
        self.assertContains(response, "field-receive_url")

    def test_copyablefields_admin(self):
        class TestCopyableFieldAdmin(CopyableFieldsAdmin):
            copyable_fields = ("session_id", "username")

        options = dict(username="bobby", session_id="1")
        radius_acc = self._create_radius_accounting(**options)
        ma = TestCopyableFieldAdmin(RadiusAccounting, AdminSite)
        path = reverse(
            "admin:test_project_radiusaccounting_change", args=[radius_acc.pk]
        )
        self.assertEqual(
            ma.get_readonly_fields(self.client.request, radius_acc),
            TestCopyableFieldAdmin.copyable_fields,
        )
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "field-username")
        self.assertContains(response, "field-session_id")

    def test_invalid_copyablefields_admin_error(self):
        class TestCopyableFieldAdmin(CopyableFieldsAdmin):
            pass

        ma = TestCopyableFieldAdmin(Project, AdminSite)
        ma.copyable_fields = ("invalid_field",)
        copyable_field_err = "('invalid_field',) not in TestCopyableFieldAdmin.fields"
        with self.assertRaises(CopyableFieldError) as err:
            ma.get_fields(self.client.request)
        self.assertIn(copyable_field_err, err.exception.args[0])

    def test_copyablefields_admin_default_uuid_method(self):
        """CopyableFieldsAdmin should provide a default uuid method.

        This allows subclasses to use copyable_fields = ("uuid",) without
        having to define their own uuid() method and short_description.
        The uuid method should return obj.pk and have short_description
        "UUID".
        """

        class TestAdminWithUuid(CopyableFieldsAdmin):
            copyable_fields = ("uuid",)

        p = Project.objects.create(name="test-default-uuid")
        ma = TestAdminWithUuid(Project, AdminSite())
        # Verify the uuid method exists and returns obj.pk
        self.assertTrue(hasattr(ma, "uuid"))
        self.assertEqual(ma.uuid(p), p.pk)
        # Verify short_description is set
        self.assertEqual(ma.uuid.short_description, "UUID")

    def test_copyablefields_admin_fields_order(self):
        path = reverse("admin:test_project_project_add")
        self.client.get(path)
        ma = ProjectAdmin(Project, self.site)
        # 'uuid' should be missing from ma.get_fields()
        # because we're testing the project admin add form,
        # and now we're adding it here again only to assert the admin field order
        self.assertEqual(ma.fields, ("uuid", *ma.get_fields(self.client.request)))
        self.assertEqual(
            ma.readonly_fields, ma.get_readonly_fields(self.client.request)
        )

    def test_receive_url_admin(self):
        p = Project.objects.create(name="test_receive_url_admin_project")
        ma = ProjectAdmin(Project, self.site)
        ma.receive_url_baseurl = "http://chanedbasedurl"

        url = ma.receive_url(p)

        self.assertIn(str(p.id), url)
        self.assertIn(p.key, url)
        self.assertIn("http://chanedbasedurl", url)

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "test_receive_url_admin_project")

    def test_receive_url_field_in_change(self):
        p = Project.objects.create(name="test_receive_url_change")
        path = reverse("admin:test_project_project_change", args=[p.pk])
        expected_receive_url = "http://testserver/api/v1/receive_project/"
        response = self.client.get(path)
        self.assertContains(response, "field-receive_url")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, expected_receive_url)

    def test_stacked_inline_help_text(self):
        project = Project.objects.create(name="test_receive_url_change")
        Operator.objects.create(first_name="Jane", last_name="Doe", project=project)
        path = reverse("admin:test_project_project_change", args=[project.pk])
        response = self.client.get(path)
        self.assertContains(
            response, "Only added operators will have permission to access the project."
        )
        self.assertContains(response, "https://github.com/openwisp/openwisp-utils/")
        # Response should contain static in 'icon_url'
        self.assertContains(
            response, '<img src="/static/admin/img/icon-alert.svg">', html=True
        )

    def test_admin_theme_css_setting(self):
        # test for improper configuration : not a list
        with patch.object(
            admin_theme_settings, "OPENWISP_ADMIN_THEME_LINKS", "string instead of list"
        ):
            self.assertIn(
                "OPENWISP_ADMIN_THEME_LINKS",
                str(admin_theme_settings_checks(OpenWispAdminThemeConfig)[0]),
            )
        # test for improper configuration : list_elements != type(dict)
        with patch.object(
            admin_theme_settings,
            "OPENWISP_ADMIN_THEME_LINKS",
            ["/static/custom-admin-theme.css"],
        ):
            self.assertIn(
                "OPENWISP_ADMIN_THEME_LINKS",
                str(admin_theme_settings_checks(OpenWispAdminThemeConfig)[0]),
            )
        # test for improper configuration: dict missing required keys
        with patch.object(
            admin_theme_settings, "OPENWISP_ADMIN_THEME_LINKS", [{"wrong": True}]
        ):
            self.assertIn(
                "OPENWISP_ADMIN_THEME_LINKS",
                str(admin_theme_settings_checks(OpenWispAdminThemeConfig)[0]),
            )
        # test with desired configuration
        # Here openwisp_utils.admin_theme.theme.THEME_LINKS has been
        # mocked instead of app_settings.OPENWISP_ADMIN_THEME_LINKS
        # because openwisp_utils.admin_theme.theme.THEME_LINKS creates
        # a copy of app_settings.OPENWISP_ADMIN_THEME_LINKS at project
        # startup. Therefore, mocking app_settings.OPENWISP_ADMIN_THEME_LINKS
        # will have no effect here.
        with patch(
            "openwisp_utils.admin_theme.theme.THEME_LINKS",
            [
                {
                    "href": "/static/custom-admin-theme.css",
                    "rel": "stylesheet",
                    "type": "text/css",
                    "media": "all",
                }
            ],
        ):
            response = self.client.get(reverse("admin:index"))
            self.assertContains(response, '/static/custom-admin-theme.css" media="all"')

        # test if files are loaded with staticfiles
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, '/static/admin/css/openwisp.css" media="all"')
        self.assertContains(response, '/static/menu-test.css" media="all"')
        self.assertContains(response, 'href="/static/ui/openwisp/images/favicon.svg"')
        self.assertContains(response, "/static/dummy.js")

    def test_admin_theme_static_backward_compatible(self):
        # test for backward compatibility
        with patch("openwisp_utils.admin_theme.apps.static", side_effect=ValueError):
            self.assertEqual(
                _staticfy("admin/css/openwisp.css"), "admin/css/openwisp.css"
            )
        # test static files are loaded with staticfiles
        self.assertEqual(
            _staticfy("admin/css/openwisp.css"), "/static/admin/css/openwisp.css"
        )

    def test_admin_theme_js_setting(self):
        # test for improper configuration : not a list
        with patch.object(
            admin_theme_settings, "OPENWISP_ADMIN_THEME_JS", "string instead of list"
        ):
            self.assertIn(
                "OPENWISP_ADMIN_THEME_JS",
                str(admin_theme_settings_checks(OpenWispAdminThemeConfig)[0]),
            )
        # test for improper configuration : list_elements != type(str)
        with patch.object(admin_theme_settings, "OPENWISP_ADMIN_THEME_JS", [0, 1, 2]):
            self.assertIn(
                "OPENWISP_ADMIN_THEME_JS",
                str(admin_theme_settings_checks(OpenWispAdminThemeConfig)[0]),
            )
        # test with desired configuration
        # Here openwisp_utils.admin_theme.theme.THEME_JS has been
        # mocked instead of app_settings.OPENWISP_ADMIN_THEME_JS
        # because openwisp_utils.admin_theme.theme.THEME_JS creates
        # a copy of app_settings.OPENWISP_ADMIN_THEME_JS at project
        # startup. Therefore, mocking app_settings.OPENWISP_ADMIN_THEME_JS
        # will have no effect here.
        with patch(
            "openwisp_utils.admin_theme.theme.THEME_JS",
            ["/static/openwisp-utils/js/uuid.js"],
        ):
            response = self.client.get(reverse("admin:index"))
            self.assertContains(response, 'src="/static/openwisp-utils/js/uuid.js"')

    def test_login(self):
        url = reverse("admin:login")
        with self.subTest("Test with logged in user"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, reverse("admin:index"))

        with self.subTest("Test with logged out user"):
            self.client.logout()
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "login")

    def test_filters(self):
        with self.subTest("Test when number of filters is less than equal to 4"):
            url = reverse("admin:test_project_operator_changelist")
            response = self.client.get(url)
            real_count = response.content.decode().count('class="ow-filter')
            self.assertLessEqual(real_count, 4)
            self.assertNotContains(response, 'id="ow-apply-filter"')

        with self.subTest("Test when number of filters is greater than 5"):
            url = reverse("admin:test_project_shelf_changelist")
            response = self.client.get(url)
            real_count = response.content.decode().count('class="ow-filter')
            self.assertGreater(real_count, 5)
            self.assertContains(response, 'id="ow-apply-filter"')

    def test_simple_input_filter(self):
        class TestFilter(SimpleInputFilter):
            title = "Test"
            parameter_name = "test"

        filter = TestFilter(
            request=None, params={}, model=Shelf, model_admin=ShelfAdmin
        )
        with self.assertRaises(NotImplementedError):
            filter.queryset(None, None)

    def test_input_filter(self):
        with self.assertRaises(ImproperlyConfigured):
            field = MagicMock()
            field.target_field = True
            InputFilter(
                field,
                request=None,
                params={},
                model=Shelf,
                model_admin=ShelfAdmin,
                field_path="mocked",
            )
        with self.assertRaises(ImproperlyConfigured):
            InputFilter(
                Shelf.created_at,
                request=None,
                params={},
                model=Shelf,
                model_admin=ShelfAdmin,
                field_path="created_at",
            )

    def test_ow_auto_filter_view(self):
        url = reverse("admin:ow-auto-filter")
        url = f"{url}?app_label=test_project&model_name=shelf&field_name=book"
        user = User.objects.create(
            username="operator",
            password="pass",
            email="email@email",
            is_staff=True,
            is_superuser=False,
        )
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

    def test_ow_auto_filter_view_reverse_relation(self):
        url = reverse("admin:ow-auto-filter")
        url = f"{url}?app_label=test_project&model_name=shelf&field_name=book"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_ow_autocomplete_filter_uuid_exception(self):
        url = reverse("admin:test_project_book_changelist")
        url = f"{url}?shelf__id=invalid"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "“invalid” is not a valid UUID.")

    def test_ow_autocomplete_filter_queryset_for_field(self):
        with self.subTest("Forward relation"):
            queryset = AutocompleteFilter.get_queryset_for_field(Book, "shelf")
            self.assertEqual(queryset.model, Shelf)

        with self.subTest("Many to many relation"):
            queryset = AutocompleteFilter.get_queryset_for_field(Shelf, "writers")
            self.assertEqual(queryset.model, User)

    def test_organization_radius_settings_admin(self):
        org_rad_settings = self._create_org_radius_settings(
            is_active=True,
            is_first_name_required=None,
            greeting_text=None,
            password_reset_url="http://localhost:8000/reset-password/",
        )
        url = reverse(
            "admin:test_project_organizationradiussettings_change",
            args=[org_rad_settings.pk],
        )

        blank_label = self.org_radius_settings_model._meta.get_field(
            "is_first_name_required"
        ).get_choices()[0][1]

        with self.subTest("Test default values are rendered"):
            response = self.client.get(url)
            # Overridden value is selected for BooleanChoiceField
            self.assertContains(
                response,
                '<select name="is_active" id="id_is_active">'
                '<option value="">---------</option>'
                '<option value="True" selected>Enabled</option>'
                '<option value="False">Disabled</option></select>',
                html=True,
            )
            # Default value is selected for FallbackCharChoiceField
            self.assertContains(
                response,
                '<select name="is_first_name_required" id="id_is_first_name_required">'
                f'<option value="">{blank_label}</option>'
                '<option value="disabled" selected>Disabled</option>'
                '<option value="allowed">Allowed</option>'
                '<option value="mandatory">Mandatory</option></select>',
                html=True,
            )
            # Default value is used for FallbackCharField
            self.assertContains(
                response,
                '<input type="text" name="greeting_text" value="Welcome to OpenWISP!"'
                ' class="vTextField" maxlength="200" id="id_greeting_text">',
            )
            # Overridden value is used for the FallbackURLField
            self.assertContains(
                response,
                '<input type="url" name="password_reset_url"'
                ' value="http://localhost:8000/reset-password/"'
                ' class="vURLField" maxlength="200" id="id_password_reset_url">',
            )

        with self.subTest("Test overriding default values from admin"):
            payload = {
                # Setting the default value for FallbackBooleanChoiceField
                "is_active": "",
                # Overriding the default value for FallbackCharChoiceField
                "is_first_name_required": "allowed",
                # Overriding the default value for FallbackCharField
                "greeting_text": "Greeting text",
                # Setting the default value for FallbackURLField
                "password_reset_url": "",
                # Setting the default value for FallbackTextField
                "extra_config": "",
            }
            response = self.client.post(url, payload, follow=True)
            self.assertEqual(response.status_code, 200)
            org_rad_settings.refresh_from_db()
            self.assertEqual(org_rad_settings.is_active, False)
            self.assertEqual(org_rad_settings.is_first_name_required, "allowed")
            self.assertEqual(org_rad_settings.greeting_text, "Greeting text")
            self.assertEqual(
                org_rad_settings.password_reset_url,
                "http://localhost:8000/admin/password_change/",
            )
            self.assertEqual(org_rad_settings.extra_config, "no data")

    @patch(
        "openwisp_utils.admin_theme.system_info.settings.INSTALLED_APPS",
        ["openwisp_users", "openwisp_utils.admin_theme"],
    )
    @patch(
        "openwisp_utils.admin_theme.system_info.get_installed_openwisp_packages",
        return_value={"openwisp-utils": "1.4.0", "netjsonconfig": "1.3.0"},
    )
    def test_system_information(self, *args):
        def _assert_system_information(response):
            self.assertContains(response, "<li>openwisp-utils: 1.4.0</li>")
            self.assertContains(response, "<li>netjsonconfig: 1.3.0</li>")
            self.assertContains(response, "<h2>OS Information</h2>")
            self.assertContains(
                response,
                '<p>OpenWISP is licensed under the <a href="'
                'https://www.gnu.org/licenses/gpl-3.0.html">'
                "GNU General Public License version 3</a>.</p>",
                html=True,
            )
            self.assertContains(response, "<strong>OS version:</strong>")
            self.assertContains(response, "<strong>Kernel version:</strong>")
            self.assertContains(response, "<strong>Hardware platform:</strong>")

        with self.subTest("Test openwisp version is defined"):
            with patch("openwisp2.__openwisp_version__", "23.0.0"):
                response = self.client.get(reverse("admin:ow-info"))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "<h2>OpenWISP Version: 23.0.0</h2>")
            _assert_system_information(response)

        with self.subTest("Test openwisp version is not defined"):
            with patch(
                "openwisp_utils.admin_theme.system_info.import_string",
                side_effect=ImportError,
            ):
                response = self.client.get(reverse("admin:ow-info"))
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "<h2>OpenWISP Version")
            _assert_system_information(response)

    def test_sub_filter_applies_when_parent_active(self):
        shelf = self._create_shelf(name="horror-shelf", books_type="HORROR")
        with freeze_time(now() - timedelta(days=1)):
            self._create_book(name="b1", author="a1", shelf=shelf)
        self._create_book(name="b2", author="a2", shelf=shelf)
        fantasy_shelf = self._create_shelf(name="fantasy-shelf", books_type="FANTASY")
        self._create_book(name="b3", author="a3", shelf=fantasy_shelf)
        url = reverse("admin:test_project_book_changelist")
        response = self.client.get(
            url,
            {
                "shelf__books_type": "HORROR",
                "created": "today",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "b2</a>")
        self.assertNotContains(response, "b1</a>")
        self.assertNotContains(response, "b3</a>")
        self.assertContains(response, "1 book")

    def test_sub_filter_invalid_when_parent_not_active(self):
        url = reverse("admin:test_project_book_changelist")
        response = self.client.get(url, {"created": "has_date"})
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, url + "?e=1")

    def test_sub_filter_invalid_with_wrong_parent_value(self):
        url = reverse("admin:test_project_book_changelist")
        response = self.client.get(
            url,
            {
                "shelf__books_type": "FANTASY",
                "created": "has_date",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, url + "?e=1")

    def test_sub_filter_valid_when_parent_inactive_no_value(self):
        horror_shelf = Shelf.objects.create(name="horror-shelf", books_type="HORROR")
        fantasy_shelf = Shelf.objects.create(name="fantasy-shelf", books_type="FANTASY")
        Book.objects.create(name="b1", author="a1", shelf=horror_shelf)
        Book.objects.create(name="b2", author="a2", shelf=fantasy_shelf)
        url = reverse("admin:test_project_book_changelist")
        response = self.client.get(url, {"shelf__books_type": "FANTASY"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1 book")

    def test_sub_filter_valid_when_parent_missing_no_value(self):
        horror_shelf = Shelf.objects.create(name="horror-shelf", books_type="HORROR")
        fantasy_shelf = Shelf.objects.create(name="fantasy-shelf", books_type="FANTASY")
        b1 = Book.objects.create(name="b1", author="a1", shelf=horror_shelf)
        b2 = Book.objects.create(name="b2", author="a2", shelf=fantasy_shelf)
        url = reverse("admin:test_project_book_changelist")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, b1.name)
        self.assertContains(response, b2.name)

    def test_sub_filter_is_parent_active_no_parent(self):
        filter = CreatedSubFilter(
            request=None, params={}, model=Book, model_admin=BookAdmin
        )
        self.assertEqual(filter.is_parent_active, True)

    def test_sub_filter_is_parent_active_no_request(self):
        class NoRequestSubFilter(SubFilterMixin, SimpleInputFilter):
            title = "Test"
            parameter_name = "test"
            parent_parameter_name = "shelf__books_type"
            parent_active_values = ("HORROR",)

        filter = NoRequestSubFilter(
            request=None, params={}, model=Book, model_admin=BookAdmin
        )
        self.assertEqual(filter.is_parent_active, True)

    def test_sub_filter_is_parent_active_exact_parent_parameter_name(self):
        class ExactParentSubFilter(SubFilterMixin, SimpleInputFilter):
            title = "Test"
            parameter_name = "test"
            parent_parameter_name = "shelf__books_type"
            parent_active_values = ("HORROR",)

        request = HttpRequest()
        request.GET = {"shelf__books_type__exact": "HORROR"}
        filter = ExactParentSubFilter(
            request=request, params={}, model=Book, model_admin=BookAdmin
        )
        self.assertEqual(filter.is_parent_active, True)

    def test_sub_filter_empty_active_values(self):
        class EmptyActiveSubFilter(SubFilterMixin, SimpleInputFilter):
            title = "Test"
            parameter_name = "test"
            parent_parameter_name = "shelf__books_type"
            parent_active_values = ()

        request = HttpRequest()
        request.GET = {"shelf__books_type": "HORROR"}
        filter = EmptyActiveSubFilter(
            request=request, params={}, model=Book, model_admin=BookAdmin
        )
        self.assertFalse(EmptyActiveSubFilter.parent_active_values)
        self.assertEqual(filter.is_parent_active, False)

    def test_sub_filter_default_filter_queryset(self):
        class DefaultSubFilter(SubFilterMixin, SimpleInputFilter):
            title = "Test"
            parameter_name = "test"
            parent_parameter_name = "shelf__books_type"
            parent_active_values = ("HORROR",)

        qs = Shelf.objects.all()
        filter = DefaultSubFilter(
            request=None, params={}, model=Shelf, model_admin=ShelfAdmin
        )
        result = filter.filter_queryset(None, qs)
        self.assertIs(result, qs)

    def test_sub_filter_renders_in_group(self):
        url = reverse("admin:test_project_book_changelist")
        response = self.client.get(url)
        self.assertContains(response, '<div class="ow-filter-group">')
        self.assertContains(response, '<div class="ow-sub-filter-group">')
        self.assertContains(response, "created-date")
        self.assertContains(response, "ow-sub-filter")
        self.assertContains(response, "Created date")
        self.assertContains(response, 'data-sub-filter-parent="shelf__books_type"')

    def test_orphaned_sub_filter_not_rendered_and_logged(self):
        class OrphanedSubFilter(SubFilterMixin, SimpleListFilter):
            title = "Orphaned Filter"
            parameter_name = "orphaned"
            parent_parameter_name = "non_existent_parent"
            parent_active_values = ("value",)

            def lookups(self, request, model_admin):
                return (("value", "Value"),)

            def queryset(self, request, queryset):
                return queryset

        original_list_filter = BookAdmin.list_filter
        BookAdmin.list_filter = list(original_list_filter) + [OrphanedSubFilter]
        try:
            url = reverse("admin:test_project_book_changelist")
            with patch(
                "openwisp_utils.admin_theme.templatetags.ow_tags.logger"
            ) as mock_logger:
                response = self.client.get(url)
            # Verify orphaned sub-filter is not rendered
            self.assertNotContains(response, "Orphaned Filter")
            # Verify error was logged
            mock_logger.error.assert_called_once_with(
                "Orphaned sub-filter detected: %s with parent_parameter_name='%s'",
                "OrphanedSubFilter",
                "non_existent_parent",
            )
        finally:
            BookAdmin.list_filter = original_list_filter

    def test_changelist_renders_save_button_for_list_editable(self):
        """Ensure list-editable changes can be submitted with Django 6.1.

        Its Save button is rendered in `changelist-footer`, so this
        override must retain that footer or editable values cannot be
        saved.
        """
        shelf = self._create_shelf()
        self._create_book(shelf=shelf)
        url = reverse("admin:test_project_book_changelist")
        with self.subTest("List editable"):
            with patch.object(
                BookAdmin, "list_display", ("name", "author")
            ), patch.object(BookAdmin, "list_editable", ("author",)):
                response = self.client.get(url)
            self.assertEqual(
                response.content.count(b'name="_save"'),
                1,
                "List-editable changelists must display exactly one Save button.",
            )

        with self.subTest("No list editable"):
            response = self.client.get(url)
            self.assertNotContains(response, 'name="_save"')


class TestSelect2Admin(AdminTestMixin, CreateMixin, TestCase):
    shelf_model = Shelf

    def _get_formfield(self, model_admin, field_name="books_type"):
        db_field = model_admin.model._meta.get_field(field_name)
        return model_admin.formfield_for_choice_field(db_field, HttpRequest())

    def test_widget_applied_only_to_listed_fields(self):
        model_admin = ShelfAdmin(Shelf, self.site)

        with self.subTest("field listed in select2_fields"):
            self.assertIsInstance(
                self._get_formfield(model_admin).widget, Select2Widget
            )

        with self.subTest("field not listed in select2_fields"):
            with patch.object(ShelfAdmin, "select2_fields", ()):
                widget = self._get_formfield(model_admin).widget
            self.assertNotIsInstance(widget, Select2Widget)

    def test_widget_applied_on_inline(self):
        class ShelfInline(Select2AdminMixin, admin.TabularInline):
            model = Shelf
            select2_fields = ("books_type",)

        inline = ShelfInline(User, self.site)
        self.assertIsInstance(self._get_formfield(inline).widget, Select2Widget)

    def test_widget_attrs(self):
        with self.subTest("marker class and theme are added"):
            html = Select2Widget(choices=Shelf.TYPES).render("books_type", "HORROR")
            self.assertIn('class="openwisp-select2"', html)
            self.assertIn('data-theme="admin-autocomplete"', html)

        with self.subTest("existing classes are preserved"):
            widget = Select2Widget(attrs={"class": "custom"}, choices=Shelf.TYPES)
            self.assertIn('class="custom openwisp-select2"', widget.render("f", None))

        # django's autocomplete.js initializes ".admin-autocomplete" with an
        # AJAX data source which does not exist for choice fields.
        with self.subTest("django autocomplete class is not reused"):
            attrs = Select2Widget().build_attrs({})
            self.assertNotIn("admin-autocomplete", attrs["class"])

    def test_widget_media(self):
        media = str(Select2Widget().media)
        for asset in [
            "admin/css/vendor/select2/select2",
            "admin/css/autocomplete.css",
            "admin/js/vendor/jquery/jquery",
            "admin/js/vendor/select2/select2.full",
            "admin/js/jquery.init.js",
            "openwisp-utils/js/select2.js",
        ]:
            with self.subTest(asset=asset):
                self.assertIn(asset, media)

    def test_change_form_renders_select2_field(self):
        shelf = self._create_shelf(books_type="HORROR")
        response = self.client.get(
            reverse("admin:test_project_shelf_change", args=[shelf.pk])
        )
        self.assertContains(response, "openwisp-select2")
        self.assertContains(response, "openwisp-utils/js/select2.js")

    def test_checks(self):
        with self.subTest("valid choice field returns no errors"):
            self.assertEqual(ShelfAdmin(Shelf, self.site)._check_select2_fields(), [])

        with self.subTest("unknown field is reported"):
            with patch.object(ShelfAdmin, "select2_fields", ("invalid",)):
                errors = ShelfAdmin(Shelf, self.site)._check_select2_fields()
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0].id, "openwisp_utils.E001")
            self.assertIn("not a field of", errors[0].msg)

        with self.subTest("field without choices is reported"):
            with patch.object(ShelfAdmin, "select2_fields", ("name",)):
                errors = ShelfAdmin(Shelf, self.site)._check_select2_fields()
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0].id, "openwisp_utils.E002")
            self.assertIn("not a field with choices", errors[0].msg)

        with self.subTest("errors are returned by check()"):
            with patch.object(ShelfAdmin, "select2_fields", ("invalid",)):
                errors = ShelfAdmin(Shelf, self.site).check()
            self.assertIn("openwisp_utils.E001", [error.id for error in errors])
