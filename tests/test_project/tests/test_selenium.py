from unittest import expectedFailure
from unittest.mock import Mock, patch

from channels.testing import ChannelsLiveServerTestCase
from django.test import tag
from django.urls import reverse
from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys

from ..models import Book, Operator, Shelf
from . import CreateMixin
from .utils import SeleniumTestMixin


@tag("selenium_tests")
class TestMenu(SeleniumTestMixin, ChannelsLiveServerTestCase):
    def tearDown(self):
        super().tearDown()
        # Clear local storage
        self.web_driver.execute_script("window.localStorage.clear()")

    def _test_menu_state(self, open, is_narrow=False):
        logo = self._get_logo()
        hamburger = self._get_hamburger()
        menu_item_label = self._get_menu_home_item_label()
        menu_toggle = self._get_menu_toggle()
        container = self._get_container()
        nav = self._get_nav()
        if open:
            self.assertEqual(logo.is_displayed(), True)
            self.assertEqual(nav.is_displayed(), True)
            if is_narrow:
                self.assertEqual(hamburger.is_displayed(), True)
                self.assertEqual(menu_toggle.is_displayed(), False)
            else:
                self.assertEqual(hamburger.is_displayed(), False)
                self.assertEqual(menu_toggle.is_displayed(), True)
            self.assertEqual(menu_item_label.is_displayed(), True)
            self.assertEqual(
                menu_toggle.get_attribute("title"), self.config["minimize_menu"]
            )
            self.assertEqual(container.get_attribute("class"), "")
        else:
            if is_narrow:
                self.assertEqual(nav.is_displayed(), False)
                self.assertEqual(logo.is_displayed(), True)
                self.assertEqual(menu_toggle.is_displayed(), False)
            else:
                self.assertEqual(nav.is_displayed(), True)
                self.assertEqual(logo.is_displayed(), False)
                self.assertEqual(menu_item_label.is_displayed(), False)
                self.assertEqual(menu_toggle.is_displayed(), True)
            self.assertEqual(hamburger.is_displayed(), True)
            self.assertEqual(
                menu_toggle.get_attribute("title"), self.config["maximize_menu"]
            )
            container_class = container.get_attribute("class")
            self.assertIn(
                "toggle-menu",
                container_class,
            )

    def _test_login_and_logout_page(self, is_logged_in=True):
        if not is_logged_in:
            self.login()
        self.logout()
        # Test logout page
        hamburger = self._get_hamburger()
        logo = self._get_logo()
        self.assertEqual(hamburger.is_displayed(), False)
        self.assertEqual(logo.is_displayed(), True)
        with self.assertRaises(NoSuchElementException):
            self._get_menu_toggle()
            self._get_nav()
        main_content = self._get_main_content()
        self.assertEqual(main_content.get_attribute("class"), "m-0")
        # Test login page
        self.open(reverse("admin:login"))
        self.wait_for_visibility(By.CSS_SELECTOR, self.config["site_name_css_selector"])
        hamburger = self._get_hamburger()
        logo = self._get_logo()
        main_content = self._get_main_content()
        self.assertEqual(hamburger.is_displayed(), False)
        self.assertEqual(logo.is_displayed(), True)
        with self.assertRaises(NoSuchElementException):
            self._get_menu_toggle()
        with self.assertRaises(NoSuchElementException):
            self._get_nav()
        main_content = self._get_main_content()
        self.assertEqual(main_content.get_attribute("class"), "m-0")

    def _test_account_component(self, is_logged_in=True, is_narrow=False):
        if not is_logged_in:
            self.login()
        # should_be_visible:
        #     should account_button username be visible on the screen.
        #     if medium and wide: True
        #     else: False
        should_be_visible = not is_narrow
        if is_narrow:
            menu_toggle = self._get_hamburger()
        else:
            menu_toggle = self._get_menu_toggle()
        account_button = self._get_account_button()
        account_dropdown = self._get_account_dropdown()
        account_button_username = self._get_account_button_username()
        account_dropdown_username = self._get_account_dropdown_username()
        with self.subTest("Test account button and username visiblility"):
            # When menu is open
            self._open_menu()
            self.assertEqual(account_button.is_displayed(), True)
            self.assertEqual(account_button_username.is_displayed(), should_be_visible)
            # When menu is close
            menu_toggle.click()
            self.assertEqual(account_button.is_displayed(), True)
            self.assertEqual(account_button_username.is_displayed(), should_be_visible)

        with self.subTest("Test account dropdown visibility"):
            self.assertEqual(account_dropdown.is_displayed(), False)
            account_button.click()
            self.assertEqual(account_dropdown.is_displayed(), True)
            if should_be_visible:
                self.assertEqual(account_dropdown_username.is_displayed(), False)
            else:
                self.assertEqual(account_dropdown_username.is_displayed(), True)
            account_button.click()
            self.assertEqual(account_dropdown.is_displayed(), False)

    def _test_menu_dropdown(self, is_narrow=False, is_medium=False):
        self._open_menu()
        mg_head = self._get_test_mg_head()
        mg_label = self._get_test_mg_label()
        mg_dropdown = self._get_test_mg_dropdown()
        mg_icon = self._get_test_mg_icon()
        main_content = self._get_main_content()
        mg_dropdown_label = self._get_test_mg_dropdown_label()
        with self.subTest("Test menu dropdown when menu is open"):
            # When menu group is not visible
            self.assertEqual(mg_dropdown.is_displayed(), False)
            self.assertEqual(mg_label.is_displayed(), True)
            # Test mg dropdown gets visible on clicking mg head
            mg_head.click()
            self.assertEqual(mg_dropdown.is_displayed(), True)
            self.assertEqual(mg_dropdown_label.is_displayed(), False)
            # Test mg dropdown gets invisible on clicking mg head again
            mg_head.click()
            self.assertEqual(mg_dropdown.is_displayed(), False)
            # Test menu dropdown gets invisible when clicked outside on wide screen
            if not is_medium and not is_narrow:
                mg_head.click()  # Show dropdown
                main_content.click()
                self.assertEqual(mg_dropdown.is_displayed(), False)

        if is_narrow:
            # Do not test when menu is not visible
            return
        with self.subTest("Test menu dropdown when menu is closed"):
            self._close_menu()
            # Test mg_dropdown is not visible
            self.assertEqual(mg_dropdown.is_displayed(), False)
            self.assertEqual(mg_label.is_displayed(), False)
            self.assertEqual(mg_icon.is_displayed(), True)
            # Test mg dropdown gets visible on clicking mg head
            mg_head.click()
            self.wait_for_visibility(By.CSS_SELECTOR, "#mg-dropdown-32")
            self.assertEqual(mg_dropdown_label.is_displayed(), True)
            # Test mg dropdown gets invisible on clicking mg head
            mg_head.click()
            self.assertEqual(mg_dropdown.is_displayed(), False)
            # Test menu dropdown gets invisible when clicked outside
            mg_head.click()  # Show dropdown
            main_content.click()
            self.assertEqual(mg_dropdown.is_displayed(), False)

        with self.subTest("Test visibilty of menu label when menu is closed"):
            self._close_menu()
            actions = ActionChains(self.web_driver)
            actions.move_to_element(mg_head)
            # clicking twice forces the hover action
            # to work consistently, without this it may
            # yield inconsistent results in automated tests
            actions.click(mg_head)
            actions.click(mg_head)
            actions.perform()
            self.wait_for_visibility(
                By.CSS_SELECTOR, "#mg-control-32 > div:nth-child(1) > span:nth-child(2)"
            )
            mg_head.click()
            actions.move_to_element(mg_head)
            actions.perform()
            self.assertEqual(mg_label.is_displayed(), False)

    def _test_popup_page(self):
        url = reverse("admin:auth_user_add") + "?_to_field=id&_popup=1"
        self.open(url)
        with self.assertRaises(NoSuchElementException):
            self._get_menu()
        self.open(reverse("admin:index"))

    def test_addition_of_transition_effect(self):
        # On Github Actions CI is resulting in a slightly different value
        transitions = ["none 0s ease 0s", "none"]
        # none because transition has been set to none during tests
        self.login()
        menu = self.find_element(By.ID, "menu")
        main_content = self._get_main_content()
        menu_toggle = self._get_menu_toggle()
        self.assertIn(menu.value_of_css_property("transition"), transitions)
        self.assertIn(main_content.value_of_css_property("transition"), transitions)
        self.assertIn(menu_toggle.value_of_css_property("transition"), transitions)

    def test_menu_on_wide_screen(self):
        self.login()
        with self.subTest("Test menu is open on first load"):
            self._test_menu_state(True)
        with self.subTest("Test menu remains open on page change or refresh"):
            self.web_driver.refresh()
            self.wait_for_visibility(
                By.CSS_SELECTOR, self.config["site_name_css_selector"]
            )
            self._test_menu_state(True)
        menu_toggle = self._get_menu_toggle()
        with self.subTest("Test menu gets closed on clicking menu-toggle"):
            menu_toggle.click()
            self._test_menu_state(False)

        with self.subTest("Test menu menu remains close on page change or refresh"):
            self.web_driver.refresh()
            self.wait_for_visibility(
                By.CSS_SELECTOR, self.config["hamburger_css_selector"]
            )
            self._test_menu_state(False)
        menu_toggle = self._get_menu_toggle()
        with self.subTest("Test menu gets open on clicking menu-toggle"):
            menu_toggle.click()
            self._test_menu_state(True)
        hamburger = self._get_hamburger()
        self._close_menu()
        with self.subTest("Test menu gets open on clicking hamburger"):
            hamburger.click()
            self._test_menu_state(True)
        self._test_account_component()
        self._test_menu_dropdown()
        self._open_menu()
        with self.subTest("Test menu on popup page"):
            self._test_popup_page()
        self._test_login_and_logout_page()

    def test_active_menu_group(self):
        """The active group should close only when the menu, is clicked, otherwise it should remain open."""
        self.login()
        url = reverse("admin:auth_user_changelist")
        self.open(url)
        self.wait_for_visibility(By.CSS_SELECTOR, self.config["site_name_css_selector"])
        with self.subTest("Test active menu group on wide screen"):
            active_mg = self._get_active_mg()
            account_button = self._get_account_button()
            toggle_button = self._get_menu_toggle()
            self.assertEqual(active_mg.is_displayed(), True)
            account_button.click()
            self.assertEqual(active_mg.is_displayed(), True)
            toggle_button.click()
            self.assertEqual(active_mg.is_displayed(), False)
            toggle_button.click()
            self.assertEqual(active_mg.is_displayed(), True)
            # now close the group
            mg_head = self._get_active_mg_head()
            mg_head.click()
            self.assertEqual(active_mg.is_displayed(), False)
            toggle_button.click()
            self.assertEqual(active_mg.is_displayed(), False)
            toggle_button.click()
            self.assertEqual(active_mg.is_displayed(), False)

        with self.subTest("Test active menu group on medium screen"):
            self.web_driver.set_window_size(980, 600)
            self.web_driver.refresh()
            self.wait_for_visibility(
                By.CSS_SELECTOR, self.config["hamburger_css_selector"]
            )
            active_mg = self._get_active_mg()
            toggle_button = self._get_menu_toggle()
            self.assertEqual(active_mg.is_displayed(), False)
            toggle_button.click()
            self.assertEqual(active_mg.is_displayed(), True)
            mg_head = self._get_active_mg_head()
            mg_head.click()
            toggle_button.click()
            toggle_button.click()
            self.assertEqual(active_mg.is_displayed(), False)

        with self.subTest("Test active menu group on narrow screen"):
            self.web_driver.set_window_size(450, 600)
            self.web_driver.refresh()
            active_mg = self._get_active_mg()
            hamburger = self._get_hamburger()
            account_button = self._get_account_button()
            self.wait_for_visibility(
                By.CSS_SELECTOR, self.config["hamburger_css_selector"]
            )
            hamburger.click()
            self.assertEqual(active_mg.is_displayed(), True)
            account_button.click()
            self.assertEqual(active_mg.is_displayed(), True)
            mg_head = self._get_active_mg_head()
            mg_head.click()
            hamburger.click()
            hamburger.click()
            self.assertEqual(active_mg.is_displayed(), False)
        self.web_driver.set_window_size(1366, 768)

    def test_menu_on_medium_screen(self):
        self.login()
        self.web_driver.set_window_size(980, 600)
        menu_toggle = self._get_menu_toggle()
        menu_backdrop = self._get_menu_backdrop()
        with self.subTest("Test menu remains close on first load"):
            self._test_menu_state(False)
            self.assertEqual(menu_backdrop.is_displayed(), False)
        with self.subTest("Test menu gets open on clicking menu_toggle"):
            menu_toggle.click()
            self._test_menu_state(True)
            self.assertEqual(menu_backdrop.is_displayed(), True)

        with self.subTest("Test menu gets closed on clicking menu_backdrop"):
            menu_backdrop.click()
            self._test_menu_state(False)
            self.assertEqual(menu_backdrop.is_displayed(), False)
        self._open_menu()
        self.web_driver.refresh()
        self.wait_for_visibility(By.CSS_SELECTOR, self.config["hamburger_css_selector"])
        with self.subTest("Test menu remains close on page change or refresh"):
            self._test_menu_state(False)
        self._test_account_component()
        self._test_menu_dropdown(is_medium=True)
        with self.subTest("Test menu on popup page"):
            self._test_popup_page()
        # Test active menu group
        self._test_login_and_logout_page()
        self.web_driver.set_window_size(1366, 768)

    def test_menu_on_narrow_screen(self):
        self.login()
        self.web_driver.set_window_size(450, 600)
        hamburger = self._get_hamburger()
        menu_backdrop = self._get_menu_backdrop()
        with self.subTest("Test menu remains close on first load"):
            self._test_menu_state(False, is_narrow=True)
            self.assertEqual(menu_backdrop.is_displayed(), False)
        with self.subTest("Test opening of menu"):
            hamburger.click()
            self._test_menu_state(True, is_narrow=True)
            self.assertEqual(menu_backdrop.is_displayed(), False)
        self.web_driver.refresh()
        with self.subTest("Test menu do not remain open on page change or refresh"):
            self._test_menu_state(False, is_narrow=True)
        self._test_account_component(is_narrow=True)
        self._test_menu_dropdown(is_narrow=True)
        with self.subTest("Test menu on popup page"):
            self._test_popup_page()
        self._test_login_and_logout_page()
        self.web_driver.set_window_size(1366, 768)


@tag("selenium_tests")
class TestBasicFilter(SeleniumTestMixin, ChannelsLiveServerTestCase, CreateMixin):
    shelf_model = Shelf
    book_model = Book

    def setUp(self):
        super().setUp()
        self.web_driver.set_window_size(1600, 768)
        self._create_test_data()

    def _create_test_data(self):
        # create two users
        tester1 = self._create_admin(username="tester1")
        self._create_admin(username="tester2")
        # creating 2 Horror and 2 Fantasy shelfs.
        # tester1 is the owner of all books
        for i in range(2):
            horror_shelf = self._create_shelf(
                name="horror" + str(i), books_type="HORROR", owner=tester1
            )
        for i in range(2):
            fantasy_shelf = self._create_shelf(
                name="fantasy" + str(i), books_type="FANTASY", owner=tester1
            )
        self._create_book(name="horror book", shelf=horror_shelf)
        self._create_book(name="fantasy book", shelf=fantasy_shelf)

    def test_shelf_filter(self):
        # It has total number of filters greater than 4
        self.login()
        url = reverse("admin:test_project_shelf_changelist")
        self.open(url)
        dropdown = self._get_filter_dropdown("type-of-book")
        title = self._get_filter_title("type-of-book")
        main_content = self._get_main_content()
        selected_option = self._get_filter_selected_option("type-of-book")
        with self.subTest("Test visibility of filter"):
            self.assertEqual(self.check_exists_by_id("ow-changelist-filter"), True)

        with self.subTest("Test visibility of filter button"):
            self.assertEqual(self.check_exists_by_id("ow-apply-filter"), True)

        with self.subTest("Test filter dropdown is not visible"):
            self.assertEqual(dropdown.is_displayed(), False)

        with self.subTest("Test anchor tag in filter options"):
            self.assertEqual(
                self.check_exists_by_css_selector(".type-of-book .filter-options a"),
                True,
            )

        with self.subTest("Test filter dropdown is visbility"):
            title.click()
            self.wait_for_dropdown("type-of-book")
            self.assertEqual(dropdown.is_displayed(), True)
            title.click()
            self.assertEqual(dropdown.is_displayed(), False)
            title.click()
            self.wait_for_dropdown("type-of-book")
            self.assertEqual(dropdown.is_displayed(), True)
            main_content.click()
            self.assertEqual(dropdown.is_displayed(), False)

        with self.subTest("Test changing of filter option"):
            title.click()  # Open dropdown
            self.wait_for_dropdown("type-of-book")
            old_value = selected_option.get_attribute("innerText")
            fantasy_option = self._get_filter_anchor("books_type__exact=FANTASY")
            fantasy_option.click()
            self.assertEqual(dropdown.is_displayed(), False)
            self.assertNotEqual(selected_option.get_attribute("innerText"), old_value)
            self.assertEqual(selected_option.get_attribute("innerText"), "Fantasy")

        filter_button = self._get_filter_button()
        with self.subTest("Test apply filter"):
            filter_button.click()
            self.wait_for_visibility(By.CSS_SELECTOR, "#site-name")
            self.assertEqual(self.check_exists_by_id("changelist-filter-clear"), True)
            paginator = self.find_element(By.CSS_SELECTOR, ".paginator")
            self.assertEqual(
                paginator.get_attribute("innerText").splitlines()[-1], "2 shelfs"
            )

        with self.subTest("Test clear filter button"):
            clear_button = self._get_clear_button()
            clear_button.click()
            self.wait_for_visibility(By.CSS_SELECTOR, "#site-name")
            paginator = self.find_element(By.CSS_SELECTOR, ".paginator")
            self.assertEqual(
                paginator.get_attribute("innerText").splitlines()[-1], "4 shelfs"
            )

        with self.subTest("Test multiple filters"):
            # Select Fantasy book type
            books_type_title = self._get_filter_title("type-of-book")
            owner_filter_xpath = '//*[@id="select2-id-owner_id-dal-filter-container"]'
            owner_filter_option_xpath = (
                '//*[@id="select2-id-owner_id-dal-filter-results"]'
                '/li[normalize-space(.)="tester2"]'
            )
            owner_filter = self.find_element(By.XPATH, owner_filter_xpath)
            books_type_title.click()
            fantasy_option = self._get_filter_anchor("books_type__exact=FANTASY")
            fantasy_option.click()
            owner_filter.click()
            self.wait_for(
                "visibility_of_element_located", By.XPATH, owner_filter_option_xpath
            )
            owner_option = self.find_element(By.XPATH, owner_filter_option_xpath)
            owner_option.click()
            filter_button = self._get_filter_button()
            filter_button.click()
            self.wait_for_visibility(By.CSS_SELECTOR, "#site-name")
            paginator = self.find_element(By.CSS_SELECTOR, ".paginator")
            self.assertEqual(
                paginator.get_attribute("innerText").splitlines()[-1], "0 shelfs"
            )

    def test_book_filter(self):
        # It has total number of filters less than 4
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(url)
        with self.subTest("Test visibility of filter"):
            self.assertEqual(self.check_exists_by_id("ow-changelist-filter"), True)

        with self.subTest("Test filter button is visible"):
            # The filter button should be visible even if there are less than 4 filters,
            # because it is required for the sub filter to work.
            self.assertEqual(self.check_exists_by_id("ow-apply-filter"), True)

        with self.subTest("Test anchor tag in filter options"):
            self.assertEqual(
                self.check_exists_by_css_selector(".name .filter-options a"), True
            )

        with self.subTest("Test dropdown and apply filter"):
            dropdown = self._get_filter_dropdown("name")
            title = self._get_filter_title("name")
            option = self._get_filter_anchor("name=horror+book")
            selected_option = self._get_filter_selected_option("name")
            old_value = selected_option.get_attribute("innerText")
            self.assertEqual(dropdown.is_displayed(), False)
            title.click()
            self.wait_for_dropdown("name")
            self.assertEqual(dropdown.is_displayed(), True)
            option.click()
            self.wait_for_visibility(By.CSS_SELECTOR, "#site-name")
            selected_option = self._get_filter_selected_option("name")
            self.assertNotEqual(old_value, selected_option.get_attribute("innerText"))
            self.assertEqual(selected_option.get_attribute("innerText"), "horror book")
            self.web_driver.find_element(By.CSS_SELECTOR, "#ow-apply-filter").click()
            # Wait for page to settle
            self.wait_for(
                "presence_of_element_located",
                By.CSS_SELECTOR,
                "#changelist",
            )
            paginator = self.find_element(By.CSS_SELECTOR, ".paginator")
            self.assertEqual(
                paginator.get_attribute("innerText").splitlines()[-1], "1 book"
            )

    def test_filter_controls_aligned_with_last_autocomplete_filter(self):
        self.web_driver.set_window_size(2600, 900)
        self.login()
        url = reverse("admin:test_project_shelf_changelist")
        self.open(f"{url}?books_type__exact=HORROR")
        self.wait_for_visibility(By.CSS_SELECTOR, ".auto-filter .select2-selection")
        self.web_driver.execute_async_script(
            "const done = arguments[0]; setTimeout(done, 500);"
        )
        gap, overflows = self.web_driver.execute_script("""
            const slider = document.querySelector(".ow-filter-slider");
            const last = slider.querySelector(
                ".slider > :last-child .select2-container"
            );
            const controls = document.querySelector(".filters-control");
            return [
                controls.getBoundingClientRect().right
                    - last.getBoundingClientRect().right,
                slider.scrollWidth > slider.clientWidth,
            ];
            """)
        self.assertFalse(overflows)
        self.assertAlmostEqual(gap, 0, delta=3)

    def test_clear_filters_hidden_without_active_filters(self):
        self.login()
        url = reverse("admin:test_project_shelf_changelist")
        for query in ["q=shelf", "o=1", "p=1"]:
            with self.subTest(query):
                self.open(f"{url}?{query}")
                self.wait_for_visibility(By.CSS_SELECTOR, ".filters-control")
                self.assertFalse(self.check_exists_by_id("changelist-filter-clear"))


@tag("selenium_tests")
class TestInputFilters(SeleniumTestMixin, CreateMixin, ChannelsLiveServerTestCase):
    shelf_model = Shelf

    def test_input_filters(self):
        url = reverse("admin:test_project_shelf_changelist")
        user = self._create_user()
        horror_shelf = self._create_shelf(
            name="Horror", books_type="HORROR", owner=self.admin
        )
        self._create_shelf(name="Factual", books_type="FACTUAL", owner=user)
        self.login()
        horror_result_xpath = (
            '//*[@id="result_list"]/tbody/tr/th/a[contains(text(), "Horror")]'
        )
        factual_result_xpath = (
            '//*[@id="result_list"]/tbody/tr/th/a[contains(text(), "Factual")]'
        )

        with self.subTest("Test SimpleInputFilter"):
            self.open(url)

            if "test_project/shelf/" not in self.web_driver.current_url:
                self.open(url)

            input_field = self.wait_for_presence(By.CSS_SELECTOR, "input[name=shelf]")

            input_field.send_keys("Horror")
            self._get_filter_button().click()
            # Horror shelf is present
            self.wait_for_visibility(By.XPATH, horror_result_xpath)
            with self.assertRaises(NoSuchElementException):
                # Factual shelf is absent
                self.web_driver.find_element(By.XPATH, factual_result_xpath)
            # Both shelves should be present after clearing filter
            self.find_element(By.CSS_SELECTOR, ".field-clear").click()
            self.find_element(By.XPATH, horror_result_xpath)
            self.find_element(By.XPATH, factual_result_xpath)

        with self.subTest("Test InputFilter"):
            self.open(url)
            input_field = self._get_input_filter()
            input_field.send_keys("HORROR")
            self._get_filter_button().click()
            # Horror shelf is present
            self.find_element(By.XPATH, horror_result_xpath)
            with self.assertRaises(NoSuchElementException):
                # Factual shelf is absent
                self.web_driver.find_element(By.XPATH, factual_result_xpath)
            # Both shelves should be present after clearing filter
            self.find_element(By.CSS_SELECTOR, ".field-clear").click()
            self.find_element(By.XPATH, horror_result_xpath)
            self.find_element(By.XPATH, factual_result_xpath)

        with self.subTest("Test InputFilter: UUID"):
            self.open(url)
            input_field = self.find_element(By.CSS_SELECTOR, "input[name=id__exact]")
            input_field.send_keys(str(horror_shelf.id))
            self._get_filter_button().click()
            # Horror shelf is present
            self.find_element(By.XPATH, horror_result_xpath)
            with self.assertRaises(NoSuchElementException):
                # Factual shelf is absent
                self.web_driver.find_element(By.XPATH, factual_result_xpath)
            # Both shelves should be present after clearing filter
            self.find_element(By.CSS_SELECTOR, ".field-clear").click()
            self.find_element(By.XPATH, horror_result_xpath)
            self.find_element(By.XPATH, factual_result_xpath)

        with self.subTest("Test InputFilter: Related field"):
            admin_xpath = f'//*[@id="result_list"]/tbody/tr/th/a[contains(text(), "{self.admin.username}")]'
            user_xpath = f'//*[@id="result_list"]/tbody/tr/th/a[contains(text(), "{user.username}")]'
            self.open(reverse("admin:auth_user_changelist"))
            input_field = self.find_element(
                By.XPATH,
                '//*[@id="ow-changelist-filter"]/div[1]/div/div/div[2]/div[1]/form/input',
                wait_for="presence",
            )
            input_field.send_keys(str(horror_shelf.id))
            self._get_filter_button().click()
            # Admin user is present
            self.find_element(By.XPATH, admin_xpath)
            with self.assertRaises(NoSuchElementException):
                # User is absent
                self.web_driver.find_element(By.XPATH, user_xpath)
            # Both users should be present after clearing filter
            self.find_element(By.CSS_SELECTOR, ".field-clear").click()
            self.find_element(By.XPATH, admin_xpath)
            self.find_element(By.XPATH, user_xpath)


@tag("selenium_tests")
class TestDashboardCharts(SeleniumTestMixin, CreateMixin, ChannelsLiveServerTestCase):
    def setUp(self):
        super().setUp()
        self.web_driver.set_window_size(1600, 768)

    def test_pie_chart_zero_annotation(self):
        Operator.objects.all().delete()
        self.login()
        url = reverse("admin:index")
        self.open(url)
        annotation_text = self.wait_for_visibility(
            By.CSS_SELECTOR,
            ".operator-project-distribution .annotation-text tspan",
        )
        self.assertEqual(annotation_text.text, "0")


@tag("selenium_tests")
class TestAutocompleteFilter(
    SeleniumTestMixin, CreateMixin, ChannelsLiveServerTestCase
):
    shelf_model = Shelf
    book_model = Book

    def setUp(self):
        super().setUp()
        self.login()

    def test_autocomplete_shelf_filter(self):
        url = reverse("admin:test_project_book_changelist")
        user = self._create_user()
        horror_shelf = self._create_shelf(
            name="Horror", books_type="HORROR", owner=self.admin
        )
        factual_shelf = self._create_shelf(
            name="Factual", books_type="FACTUAL", owner=user
        )
        book1 = self._create_book(name="Book 1", shelf=horror_shelf)
        book2 = self._create_book(name="Book 2", shelf=factual_shelf)
        select_id = "id-shelf__id-dal-filter"
        filter_css_selector = f"#select2-{select_id}-container"
        filter_options = f'//*[@id="select2-{select_id}-results"]/li'
        filter_option_xpath = (
            f'//*[@id="select2-{select_id}-results"]'
            f'/li[normalize-space(.)="{factual_shelf.name}"]'
        )

        result_xpath = '//*[@id="result_list"]/tbody/tr/th/a[contains(text(), "{}")]'
        self.open(url)
        self.assertIn(
            (
                '<select name="shelf__id" data-dropdown-css-class="ow2-autocomplete-dropdown"'
                f' data-empty-label="-" id="{select_id}" class="admin-autocomplete'
            ),
            self.web_driver.page_source,
        )
        self.wait_for_presence(By.CSS_SELECTOR, filter_css_selector).click()
        dropdown = self.wait_for_presence(
            By.CSS_SELECTOR, ".ow-auto-filter-positioned .select2-dropdown"
        )
        self.assertNotEqual(dropdown.value_of_css_property("box-shadow"), "none")
        self.wait_for_presence(
            By.XPATH, f'//*[contains(text(), "{horror_shelf.name}")]'
        )
        all_option = self.wait_for_presence(
            By.CSS_SELECTOR, ".ow-auto-filter-all-option"
        )
        self.assertEqual(all_option.text, "All")
        self.assertIn(horror_shelf.name, self.web_driver.page_source)
        self.assertIn(factual_shelf.name, self.web_driver.page_source)
        search_field = self.wait_for_presence(
            By.CSS_SELECTOR, ".ow-auto-filter-positioned .select2-search__field"
        )
        search_field.send_keys(factual_shelf.name)
        self.wait_until(
            lambda driver: not driver.find_elements(
                By.XPATH,
                f'//*[@id="select2-{select_id}-results"]'
                f'/li[normalize-space(.)="{horror_shelf.name}"]',
            )
            and driver.find_elements(By.XPATH, filter_option_xpath)
        )
        search_field.send_keys(Keys.ENTER)
        selection = self.wait_for_presence(By.CSS_SELECTOR, filter_css_selector)
        self.wait_until(
            lambda driver: selection.get_attribute("title") == factual_shelf.name
        )
        self.assertEqual(
            selection.get_attribute("title"),
            factual_shelf.name,
            "Pressing Enter should select the highlighted search match",
        )
        self.assertTrue(
            self.web_driver.find_elements(
                By.CSS_SELECTOR, ".auto-filter .select2-selection__clear"
            ),
            "Selecting a value from an empty filter should restore the clear control",
        )
        selection.click()
        open_dropdown = self.wait_for_presence(
            By.CSS_SELECTOR, ".select2-container--open.ow-auto-filter-positioned"
        )
        self.web_driver.execute_async_script(
            "const done = arguments[arguments.length - 1];"
            "requestAnimationFrame(() => requestAnimationFrame(done));"
        )
        self.assertEqual(open_dropdown.value_of_css_property("position"), "absolute")
        selection_bottom = self.web_driver.execute_script(
            "return arguments[0].getBoundingClientRect().bottom;",
            self.find_element(By.CSS_SELECTOR, filter_css_selector),
        )
        dropdown_top = self.web_driver.execute_script(
            "return arguments[0].getBoundingClientRect().top;",
            open_dropdown.find_element(By.CSS_SELECTOR, ".select2-dropdown"),
        )
        self.assertAlmostEqual(selection_bottom, dropdown_top, delta=2)
        previous_padding = self.web_driver.execute_script(
            "const prev = document.body.style.paddingBottom;"
            "document.body.style.paddingBottom = '600px';"
            "window.scrollTo(0, 200);"
            "window.dispatchEvent(new Event('scroll'));"
            "return prev;"
        )
        try:
            self.web_driver.execute_async_script(
                "const done = arguments[arguments.length - 1];"
                "requestAnimationFrame(() => requestAnimationFrame(done));"
            )
            scrolled_selection_bottom = self.web_driver.execute_script(
                "return arguments[0].getBoundingClientRect().bottom;",
                self.find_element(By.CSS_SELECTOR, filter_css_selector),
            )
            scrolled_dropdown_top = self.web_driver.execute_script(
                "return arguments[0].getBoundingClientRect().top;",
                open_dropdown.find_element(By.CSS_SELECTOR, ".select2-dropdown"),
            )
            self.assertAlmostEqual(
                scrolled_selection_bottom, scrolled_dropdown_top, delta=2
            )
        finally:
            self.web_driver.execute_script(
                "window.scrollTo(0, 0);"
                "document.body.style.paddingBottom = arguments[0];"
                "window.dispatchEvent(new Event('scroll'));",
                previous_padding,
            )
        self.find_element(By.CSS_SELECTOR, filter_css_selector).click()
        self.web_driver.find_element(By.CSS_SELECTOR, "#ow-apply-filter").click()
        # Wait for page to settle
        self.wait_for(
            "presence_of_element_located",
            By.CSS_SELECTOR,
            "#changelist",
        )
        self.assertIn(str(factual_shelf.id), self.web_driver.current_url)
        loaded_selection = self.wait_for_presence(By.CSS_SELECTOR, filter_css_selector)
        self.assertEqual(
            loaded_selection.get_attribute("title"),
            factual_shelf.name,
            "A filtered page load should preserve the selected shelf label",
        )
        self.assertIn(factual_shelf.name, loaded_selection.text)
        with self.assertRaises(NoSuchElementException):
            # Book 1 is absent
            self.web_driver.find_element(By.XPATH, result_xpath.format(book1.name))
        # Book 2 is present
        self.find_element(By.XPATH, result_xpath.format(book2.name))
        # "shelf" field is not nullable, therefore none option should be absent
        self.find_element(By.CSS_SELECTOR, filter_css_selector).click()
        self.find_element(By.CSS_SELECTOR, ".select2-container--open")
        selected_option = self.wait_for_presence(By.XPATH, filter_option_xpath)
        other_option = self.wait_for_presence(
            By.XPATH,
            f'//*[@id="select2-{select_id}-results"]'
            f'/li[normalize-space(.)="{horror_shelf.name}"]',
        )
        self.assertEqual(other_option.get_attribute("aria-selected"), "false")
        self.web_driver.execute_script(
            "arguments[0].classList.add('select2-results__option--highlighted');"
            "getComputedStyle(arguments[0]).backgroundColor;",
            other_option,
        )
        self.wait_until(
            lambda driver: driver.execute_script(
                "return arguments[0].getAnimations({subtree: false}).length === 0;",
                other_option,
            )
        )
        self.assertNotEqual(
            selected_option.value_of_css_property("background-color"),
            other_option.value_of_css_property("background-color"),
            "The selected shelf and highlighted shelf should look different",
        )
        for option in self.web_driver.find_elements(By.XPATH, filter_options):
            self.assertNotEqual(option.text, "-")

    def test_autocomplete_owner_filter(self):
        """Tests the null option of the AutocompleteFilter."""
        url = reverse("admin:test_project_shelf_changelist")
        user = self._create_user()
        horror_shelf = self._create_shelf(
            name="Horror", books_type="HORROR", owner=self.admin
        )
        factual_shelf = self._create_shelf(
            name="Factual", books_type="FACTUAL", owner=user
        )
        select_id = "id-owner_id-dal-filter"
        filter_css_selector = f"#select2-{select_id}-container"
        filter_null_option_xpath = (
            f'//*[@id="select2-{select_id}-results"]' '/li[normalize-space(.)="-"]'
        )
        result_xpath = '//*[@id="result_list"]/tbody/tr/th/a[contains(text(), "{}")]'
        self.open(url)
        self.assertIn(
            (
                '<select name="owner_id" data-dropdown-css-class="ow2-autocomplete-dropdown"'
                f' data-empty-label="-" id="{select_id}" class="admin-autocomplete'
            ),
            self.web_driver.page_source,
        )
        self.wait_for_visibility(By.CSS_SELECTOR, filter_css_selector).click()
        self.wait_for_presence(By.CSS_SELECTOR, ".select2-container--open")
        for username in (self.admin.username, user.username):
            self.wait_for_presence(
                By.XPATH,
                f'//*[@id="select2-{select_id}-results"]'
                f'/li[normalize-space(.)="{username}"]',
            )
        self.wait_for_visibility(By.CSS_SELECTOR, filter_css_selector).click()
        self.wait_for_visibility(By.CSS_SELECTOR, filter_css_selector).click()
        open_dropdown = self.wait_for_presence(
            By.CSS_SELECTOR, ".select2-container--open.ow-auto-filter-positioned"
        )
        self.web_driver.execute_async_script(
            "const done = arguments[arguments.length - 1];"
            "requestAnimationFrame(() => requestAnimationFrame(done));"
        )
        selection_bottom = self.web_driver.execute_script(
            "return arguments[0].getBoundingClientRect().bottom;",
            self.find_element(By.CSS_SELECTOR, filter_css_selector),
        )
        dropdown_top = self.web_driver.execute_script(
            "return arguments[0].getBoundingClientRect().top;",
            open_dropdown.find_element(By.CSS_SELECTOR, ".select2-dropdown"),
        )
        self.assertAlmostEqual(selection_bottom, dropdown_top, delta=2)
        self.wait_for_presence(
            By.XPATH,
            f'//*[@id="select2-{select_id}-results"]'
            f'/li[normalize-space(.)="{self.admin.username}"]',
        ).click()
        self.wait_for_presence(By.CSS_SELECTOR, filter_css_selector).click()
        self.wait_for_presence(
            By.XPATH,
            f'//*[@id="select2-{select_id}-results"]'
            f'/li[normalize-space(.)="{self.admin.username}"]',
        )
        self.wait_for_presence(By.CSS_SELECTOR, ".ow-auto-filter-all-option").click()
        selection = self.find_element(By.CSS_SELECTOR, filter_css_selector)
        self.wait_until(lambda driver: selection.text == "All")
        self.assertEqual(selection.text, "All")
        self.wait_for_presence(By.CSS_SELECTOR, filter_css_selector).click()
        self.wait_until(lambda driver: selection.text == "All")
        self.assertEqual(selection.text, "All")
        self.wait_for_presence(By.XPATH, filter_null_option_xpath).click()
        self._get_filter_button().click()
        self.assertIn("owner_id__isnull=true", self.web_driver.current_url)
        with self.assertRaises(NoSuchElementException):
            # horror_shelf is absent
            self.web_driver.find_element(
                By.XPATH, result_xpath.format(horror_shelf.name)
            )
        with self.assertRaises(NoSuchElementException):
            # factual_shelf absent
            self.web_driver.find_element(
                By.XPATH, result_xpath.format(factual_shelf.name)
            )


@tag("selenium_tests")
class TestSubFilter(SeleniumTestMixin, CreateMixin, ChannelsLiveServerTestCase):
    shelf_model = Shelf
    book_model = Book

    def setUp(self):
        super().setUp()
        self.web_driver.set_window_size(1600, 768)
        self._create_test_data()

    def _create_test_data(self):
        horror_shelf = self._create_shelf(
            name="horror-shelf",
            books_type="HORROR",
            owner=self.admin,
        )
        fantasy_shelf = self._create_shelf(
            name="fantasy-shelf",
            books_type="FANTASY",
            owner=self.admin,
        )
        for i in range(3):
            self._create_book(
                name="horror_book_" + str(i),
                author="author",
                shelf=horror_shelf,
            )
        self._create_book(
            name="fantasy_book",
            author="author",
            shelf=fantasy_shelf,
        )

    def test_sub_filter_hidden_by_default(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(url)
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter-group")
        sub_filter = self.find_element(
            By.CSS_SELECTOR,
            ".ow-filter.created-date",
            wait_for="presence",
        )
        self.assertEqual(sub_filter.value_of_css_property("display"), "none")

    def test_sub_filter_visible_when_parent_active(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(f"{url}?shelf__books_type__exact=HORROR")
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter-group")
        sub_filter = self.wait_for_visibility(
            By.CSS_SELECTOR, ".ow-filter.created-date"
        )
        self.assertNotEqual(sub_filter.value_of_css_property("display"), "none")

    def test_sub_filter_hidden_when_parent_inactive(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(f"{url}?shelf__books_type__exact=FANTASY")
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter-group")
        sub_filter = self.find_element(
            By.CSS_SELECTOR,
            ".ow-filter.created-date",
            wait_for="presence",
        )
        self.assertEqual(sub_filter.value_of_css_property("display"), "none")

    def test_sub_filter_on_page_navigation(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(f"{url}?shelf__books_type__exact=HORROR")
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter-group")
        paginator = self.find_element(By.CSS_SELECTOR, ".paginator")
        self.assertEqual(paginator.text.splitlines()[-1], "3 books")

    def test_sub_filter_applies_backend_filter(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(f"{url}?shelf__books_type__exact=HORROR&created=has_date")
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter-group")
        paginator = self.find_element(By.CSS_SELECTOR, ".paginator")
        self.assertEqual(paginator.text.splitlines()[-1], "3 books")

    def test_sub_filter_hidden_when_parent_filter_dropdown_open(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(f"{url}?shelf__books_type__exact=HORROR")
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter-group")
        # Get the sub-filter element
        sub_filter = self.find_element(By.CSS_SELECTOR, ".ow-filter.created-date")
        # Sub-filter should be visible initially when parent filter is HORROR
        self.assertNotEqual(sub_filter.value_of_css_property("display"), "none")
        # Get the parent filter in the group and its title
        filter_group = self.find_element(By.CSS_SELECTOR, ".ow-filter-group")
        parent_filter = filter_group.find_element(
            By.CSS_SELECTOR, ".ow-filter:not(.ow-sub-filter)"
        )
        parent_filter_title = parent_filter.find_element(
            By.CSS_SELECTOR, ".filter-title"
        )

        with self.subTest("Sub-filter is hidden when parent filter dropdown is open"):
            # Open the dropdown
            parent_filter_title.click()
            self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter.ow-active")
            # Check that sub-filter is hidden
            self.assertEqual(sub_filter.value_of_css_property("display"), "none")

        with self.subTest(
            "Sub-filter is visible again when parent filter dropdown is closed"
        ):
            # Close the dropdown
            parent_filter_title.click()
            # Check that sub-filter is visible again
            self.assertNotEqual(sub_filter.value_of_css_property("display"), "none")

    def test_sub_filter_selection_cleared_on_parent_change(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        # Start with HORROR parent and "today" sub-filter selected
        self.open(f"{url}?shelf__books_type__exact=HORROR&created=today")
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter-group")

        with self.subTest(
            "Sub-filter is visible when parent is HORROR (which is in parent_active_values)"
        ):
            sub_filter = self.find_element(By.CSS_SELECTOR, ".ow-filter.created-date")
            self.assertNotEqual(sub_filter.value_of_css_property("display"), "none")

        with self.subTest(
            "Changing parent filter to FANTASY (not in parent_active_values) "
            "does not cause error page (?e=1)"
        ):
            # Get the parent filter in the group
            filter_group = self.find_element(By.CSS_SELECTOR, ".ow-filter-group")
            parent_filter = filter_group.find_element(
                By.CSS_SELECTOR, ".ow-filter:not(.ow-sub-filter)"
            )
            parent_filter_title = parent_filter.find_element(
                By.CSS_SELECTOR, ".filter-title"
            )
            # Open parent filter dropdown
            parent_filter_title.click()
            self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter.ow-active")
            # Click on FANTASY option (not in parent_active_values)
            fantasy_option = parent_filter.find_element(
                By.XPATH, ".//a[contains(text(), 'Fantasy')]"
            )
            fantasy_option.click()
            # Apply button should be visible when sub-filters are present
            # Click the Apply button to submit
            apply_button = self.find_element(By.CSS_SELECTOR, "#ow-apply-filter")
            apply_button.click()
            # Wait for page to settle
            self.wait_for(
                "presence_of_element_located",
                By.CSS_SELECTOR,
                "#changelist",
            )
            # Verify URL does NOT contain error page marker
            current_url = self.web_driver.current_url
            self.assertNotIn("&e=1", current_url)

    def test_filter_controls_do_not_wrap_with_single_filter_group(self):
        self.login()
        url = reverse("admin:test_project_book_changelist")
        self.open(f"{url}?shelf__books_type__exact=HORROR")
        self.wait_for_visibility(By.CSS_SELECTOR, ".ow-filter.created-date")
        height = self.web_driver.execute_script("""
            document
                .querySelectorAll(".slider > :not(.ow-filter-group)")
                .forEach((filter) => filter.remove());
            alignFilterControls();
            return document
                .querySelector("#ow-apply-filter")
                .getBoundingClientRect().height;
            """)
        self.assertLess(height, 40, "Apply Filters button wrapped to two lines")


@tag("selenium_tests")
class TestFirefoxSeleniumHelpers(SeleniumTestMixin, ChannelsLiveServerTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_hide_loading_overlay(self):
        self.web_driver.execute_script(
            'document.body.insertAdjacentHTML("beforeend", "<div id=\'loading-overlay\'></div>");'
        )
        self.hide_loading_overlay()
        output = self.web_driver.execute_script(
            'return document.getElementById("loading-overlay").style.display'
        )
        self.assertEqual(output, "none")

    def test_get_browser_logs(self):
        self.assertEqual(self.get_browser_logs(), [])
        self.web_driver.execute_script('console.log("test")')
        self.assertEqual(
            self.get_browser_logs(), [{"level": "INFO", "message": "test"}]
        )

    def test_get_browser_errors(self):
        self.web_driver._console_logs.extend(
            [
                {
                    "level": "SEVERE",
                    "message": "resource:///modules/backup/BackupService.sys.mjs",
                },
                {
                    "level": "SEVERE",
                    "message": "TypeError: application error",
                },
                {"level": "INFO", "message": "expected lifecycle log"},
            ]
        )
        self.assertEqual(
            self.get_browser_errors(),
            [{"level": "SEVERE", "message": "TypeError: application error"}],
        )

    def test_get_browser_logs_captures_page_load_logs(self):
        # Logs emitted during page load (before readyState === "complete") must
        # be captured too; this is what distinguishes the BiDi capture from a
        # plain execute_script that only runs once the page is ready. The test
        # page also navigates an iframe after logging, which must not clear the
        # top-level page's logs (a secondary-context navigation regression).
        self.open(reverse("console-log-test-view"))
        messages = [log["message"] for log in self.get_browser_logs()]
        self.assertIn("page-load-marker", messages)

    def test_wait_for_failure(self):
        with self.assertRaises(AssertionError):
            self.wait_for_visibility(By.CSS_SELECTOR, "#thisdoesnotexist", timeout=0)

    def test_find_elements(self):
        divs = self.find_elements(By.CSS_SELECTOR, "div")
        self.assertTrue(len(divs) > 1)


@tag("selenium_tests")
class TestChromeSeleniumHelpers(SeleniumTestMixin, ChannelsLiveServerTestCase):
    browser = "chrome"

    def test_get_browser_logs(self):
        self.assertEqual(self.get_browser_logs(), [])
        self.web_driver.execute_script('console.log("test")')
        self.assertEqual(len(self.get_browser_logs()), 1)

    def test_login_waits_for_redirect_before_next_navigation(self):
        """Keep the old login document complete while its submission is pending."""
        find_element = self.find_element

        def find_with_delayed_submit(*args, **kwargs):
            element = find_element(*args, **kwargs)
            if kwargs.get("value") == '//input[@type="submit"]':
                submit = Mock(wraps=element)
                submit.click.side_effect = lambda: self.web_driver.execute_script(
                    "const form = arguments[0].form; "
                    "window.setTimeout(() => form.requestSubmit(), 300);",
                    element,
                )
                return submit
            return element

        self.assertEqual(self.web_driver.capabilities["pageLoadStrategy"], "eager")
        with patch.object(self, "find_element", side_effect=find_with_delayed_submit):
            self.login(driver=self.web_driver)
        self.assertEqual(self.web_driver.current_url, f"{self.live_server_url}/admin/")
        self.open(reverse("admin:auth_user_changelist"))
        self.assertEqual(
            self.web_driver.current_url,
            f"{self.live_server_url}{reverse('admin:auth_user_changelist')}",
        )


@tag("selenium_tests")
class TestSeleniumMixinRetryMechanism(SeleniumTestMixin, ChannelsLiveServerTestCase):
    retry_delay = 0

    @classmethod
    def setUpClass(cls):
        # We don't need browser instances for these tests.
        pass

    @classmethod
    def tearDownClass(cls):
        pass

    def test_retry_mechanism_pass(self):
        if not hasattr(self, "_test_retry_mechanism_pass_called"):
            self._test_retry_mechanism_pass_called = 1
            self.fail("Failing on first call")
        else:
            self._test_retry_mechanism_pass_called += 1

    def test_retry_mechanism_not_called(self):
        if not hasattr(self, "_test_retry_mechanism_not_called"):
            self._test_retry_mechanism_not_called = 1
        else:
            # This code should not be executed because the test
            # is called only once.
            self._test_retry_mechanism_not_called += 1
        self.assertEqual(self._test_retry_mechanism_not_called, 1)

    @expectedFailure
    def test_retry_mechanism_fails(self):
        if not hasattr(self, "_test_retry_mechanism_fails_called"):
            self._test_retry_mechanism_fails_called = 0
        self._test_retry_mechanism_fails_called += 1
        if self._test_retry_mechanism_fails_called < 5:
            self.fail("Report failed test")
