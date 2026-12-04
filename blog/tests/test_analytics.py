"""Counting readers without a script, a cookie, or a third party."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from blog.models import DailyCount

from .factories import make_post

HUMAN = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131"
# What a browser actually asks for. The test client sends no Accept header at
# all, so without this every "a person read a page" test would be testing a
# request no browser makes — and every bot test would pass because of the
# missing header rather than because of the user agent it is checking.
ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,*/*;q=0.8"
BROWSER = {"HTTP_USER_AGENT": HUMAN, "HTTP_ACCEPT": ACCEPT}


class CountingTests(TestCase):
    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")
        self.url = self.post.get_absolute_url()

    def views_of(self, key, kind=DailyCount.PAGE):
        row = DailyCount.objects.filter(kind=kind, key=key).first()
        return row.views if row else 0

    def test_a_page_view_is_counted(self):
        self.client.get(self.url, **BROWSER)

        self.assertEqual(self.views_of(self.url), 1)

    def test_a_second_view_increments_the_same_row(self):
        # One row per page per day is the whole storage design; a row per
        # visit would grow without limit.
        for _ in range(3):
            self.client.get(self.url, **BROWSER)

        self.assertEqual(self.views_of(self.url), 3)
        self.assertEqual(DailyCount.objects.filter(kind=DailyCount.PAGE).count(), 1)

    def test_the_uptime_pinger_is_not_the_most_popular_page(self):
        self.client.get("/", HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="keep-awake-worker")
        self.client.get("/", HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="UptimeRobot/2.0")

        self.assertEqual(self.views_of("/"), 0)

    def test_search_engines_are_not_counted_as_readers(self):
        self.client.get(self.url, HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="Googlebot/2.1 (+http://google.com/bot)")

        self.assertEqual(self.views_of(self.url), 0)

    def test_a_request_with_no_user_agent_is_not_counted(self):
        self.client.get(self.url)

        self.assertEqual(self.views_of(self.url), 0)

    def test_the_owner_reading_their_own_site_is_not_counted(self):
        staff = get_user_model().objects.create_user(
            "suresh", password="x", is_staff=True
        )
        self.client.force_login(staff)

        self.client.get(self.url, **BROWSER)

        self.assertEqual(self.views_of(self.url), 0)

    def test_a_missing_page_is_not_counted(self):
        self.client.get("/posts/not-a-real-post", **BROWSER)

        self.assertEqual(DailyCount.objects.count(), 0)

    def test_assets_and_machine_endpoints_are_not_counted(self):
        for path in ("/robots.txt", "/sitemap.xml", "/feed/rss"):
            with self.subTest(path=path):
                self.client.get(path, **BROWSER)

        self.assertEqual(DailyCount.objects.filter(kind=DailyCount.PAGE).count(), 0)

    def test_a_post_request_is_not_counted(self):
        self.client.post(reverse("read-later"), {"post_id": self.post.id},
                         **BROWSER)

        self.assertEqual(DailyCount.objects.count(), 0)


class ReferrerTests(TestCase):
    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")
        self.url = self.post.get_absolute_url()

    def hosts(self):
        return list(
            DailyCount.objects.filter(kind=DailyCount.REFERRER).values_list("key", flat=True)
        )

    def test_the_sending_site_is_recorded(self):
        self.client.get(self.url, **BROWSER,
                        HTTP_REFERER="https://www.google.com/search?q=beppu+onsen")

        self.assertEqual(self.hosts(), ["www.google.com"])

    def test_only_the_host_is_kept(self):
        # The full URL can carry search terms and session ids. None of that is
        # needed to know that Google sent someone.
        self.client.get(self.url, **BROWSER,
                        HTTP_REFERER="https://x.com/path?token=secret-value")

        self.assertNotIn("secret-value", str(self.hosts()))
        self.assertEqual(self.hosts(), ["x.com"])

    def test_moving_around_the_site_is_not_a_referral(self):
        self.client.get(self.url, **BROWSER,
                        HTTP_REFERER="https://blog.sureshsurkheti.com/posts")

        self.assertEqual(self.hosts(), [])

    def test_a_direct_visit_records_no_referrer(self):
        self.client.get(self.url, **BROWSER)

        self.assertEqual(self.hosts(), [])


class StatsPageTests(TestCase):
    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")

    def test_a_stranger_gets_a_404_not_a_login_redirect(self):
        # A redirect would confirm the address exists.
        self.assertEqual(self.client.get(reverse("stats")).status_code, 404)

    def test_a_signed_in_reader_who_is_not_staff_also_gets_404(self):
        user = get_user_model().objects.create_user("reader", password="x")
        self.client.force_login(user)

        self.assertEqual(self.client.get(reverse("stats")).status_code, 404)

    def test_the_owner_sees_the_numbers(self):
        self.client.get(self.post.get_absolute_url(), **BROWSER)
        staff = get_user_model().objects.create_user("suresh", password="x", is_staff=True)
        self.client.force_login(staff)

        response = self.client.get(reverse("stats"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Beppu")

    def test_it_is_kept_out_of_search_results(self):
        staff = get_user_model().objects.create_user("suresh", password="x", is_staff=True)
        self.client.force_login(staff)

        self.assertContains(self.client.get(reverse("stats")), "noindex")

    def test_robots_disallows_it(self):
        self.assertContains(self.client.get("/robots.txt"), "Disallow: /stats")

    def test_it_is_not_in_the_sitemap(self):
        self.assertNotContains(self.client.get("/sitemap.xml"), "/stats")


class ResilienceTests(TestCase):
    def test_a_counting_failure_never_costs_the_reader_the_page(self):
        """The counter is a convenience; the page is the product."""
        from unittest import mock

        post = make_post("Beppu", slug="beppu")
        with mock.patch("blog.analytics.record", side_effect=RuntimeError("boom")):
            response = self.client.get(post.get_absolute_url(), **BROWSER)

        self.assertEqual(response.status_code, 200)


class StorageShapeTests(TestCase):
    def test_two_pages_on_one_day_are_two_rows(self):
        first = make_post("One", slug="one")
        second = make_post("Two", slug="two")

        for url in (first.get_absolute_url(), second.get_absolute_url()):
            self.client.get(url, **BROWSER)

        self.assertEqual(DailyCount.objects.filter(kind=DailyCount.PAGE).count(), 2)

    def test_the_same_page_cannot_have_two_rows_for_one_day(self):
        from django.db import IntegrityError, transaction

        post = make_post("Beppu", slug="beppu")
        today = timezone.localdate()
        DailyCount.objects.create(kind=DailyCount.PAGE, key=post.get_absolute_url(),
                                  day=today, views=1)

        with self.assertRaises(IntegrityError), transaction.atomic():
            DailyCount.objects.create(kind=DailyCount.PAGE, key=post.get_absolute_url(),
                                      day=today, views=1)


class CostTests(TestCase):
    """This runs on every request, so its cost is the whole site's cost."""

    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")
        self.url = self.post.get_absolute_url()

    def _queries(self, **extra):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as captured:
            self.client.get(self.url, **BROWSER, **extra)
        return [q["sql"] for q in captured]

    def _counting(self, **extra):
        return [q for q in self._queries(**extra) if "dailycount" in q.lower()]

    def test_a_repeat_view_costs_two_writes_and_no_reads(self):
        # One for the page, one for the kind of screen it was read on. The
        # rows exist on every view but the first, so the common path is plain
        # UPDATEs — never a SELECT followed by a write.
        self._queries()  # the first view creates the rows
        counting = self._counting()

        self.assertEqual(len(counting), 2)
        for sql in counting:
            self.assertIn("UPDATE", sql.upper())
            self.assertNotIn("SELECT", sql.upper())

    def test_a_referral_costs_one_more_and_still_no_reads(self):
        referred = {"HTTP_REFERER": "https://news.ycombinator.com/"}
        self._queries(**referred)
        counting = self._counting(**referred)

        self.assertEqual(len(counting), 3)
        for sql in counting:
            self.assertIn("UPDATE", sql.upper())

    def test_a_country_header_costs_one_more_again(self):
        self._queries(HTTP_CF_IPCOUNTRY="JP")

        self.assertEqual(len(self._counting(HTTP_CF_IPCOUNTRY="JP")), 3)

    def test_an_ignored_request_touches_the_table_not_at_all(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as captured:
            self.client.get(self.url, HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="UptimeRobot/2.0")

        self.assertEqual(
            [q for q in captured.captured_queries if "dailycount" in q["sql"].lower()], []
        )


class BackupTests(TestCase):
    def test_readership_is_kept_out_of_the_content_fixture(self):
        """`make backup` dumps the blog app, which now includes counts.

        Left in, the fixture grows with every day of traffic, and the
        loaddata on a rebuilt database would write stale counts over whatever
        the live site had recorded since.
        """
        from pathlib import Path

        from django.conf import settings

        makefile = (Path(settings.BASE_DIR) / "Makefile").read_text()
        dump = makefile[makefile.index("dumpdata blog") :]

        self.assertIn("--exclude blog.DailyCount", dump[:200])


class StatsRenderingTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            "suresh", password="x", is_staff=True
        )
        self.client.force_login(self.staff)

    def test_both_ends_of_the_date_axis_are_labelled(self):
        # {{ series.last }} silently rendered nothing: Django resolves a key,
        # then an attribute, then an integer index, and a list has none of
        # those called "last".
        make_post("Beppu", slug="beppu")
        DailyCount.objects.create(
            kind=DailyCount.PAGE, key="/posts/beppu",
            day=timezone.localdate(), views=3,
        )

        body = self.client.get(reverse("stats")).content.decode()
        axis = body[body.index('class="stats__axis"') :]
        axis = axis[: axis.index("</p>")]

        self.assertEqual(axis.count("<span>"), 2)
        for span in axis.split("<span>")[1:]:
            self.assertTrue(span[: span.index("</span>")].strip())

    def test_an_empty_site_says_so_rather_than_drawing_nothing(self):
        self.assertContains(self.client.get(reverse("stats")), "first reader")


class DeviceTests(TestCase):
    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")

    def device(self):
        return DailyCount.objects.filter(kind=DailyCount.DEVICE).values_list(
            "key", flat=True
        ).first()

    def test_an_iphone_is_a_phone(self):
        self.client.get(self.post.get_absolute_url(),
                        HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Mobile/15E148")

        self.assertEqual(self.device(), "mobile")

    def test_an_android_phone_is_a_phone(self):
        self.client.get(self.post.get_absolute_url(),
                        HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="Mozilla/5.0 (Linux; Android 14; Pixel 8) Mobile Safari")

        self.assertEqual(self.device(), "mobile")

    def test_an_ipad_is_a_tablet(self):
        self.client.get(self.post.get_absolute_url(),
                        HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="Mozilla/5.0 (iPad; CPU OS 17_0) AppleWebKit/605")

        self.assertEqual(self.device(), "tablet")

    def test_an_android_tablet_is_a_tablet(self):
        # Android without "Mobile" in the agent is the convention for tablets.
        self.client.get(self.post.get_absolute_url(),
                        HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT="Mozilla/5.0 (Linux; Android 14; Tab S9) Safari")

        self.assertEqual(self.device(), "tablet")

    def test_a_laptop_is_a_desktop(self):
        self.client.get(self.post.get_absolute_url(), **BROWSER)

        self.assertEqual(self.device(), "desktop")


class CountryTests(TestCase):
    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")

    def countries(self):
        return list(
            DailyCount.objects.filter(kind=DailyCount.COUNTRY).values_list("key", flat=True)
        )

    def test_the_header_is_recorded_when_the_host_sends_it(self):
        self.client.get(self.post.get_absolute_url(), **BROWSER,
                        HTTP_CF_IPCOUNTRY="jp")

        self.assertEqual(self.countries(), ["JP"])

    def test_no_header_simply_means_no_country(self):
        # Whether it arrives is the host's choice; its absence is not an error.
        self.client.get(self.post.get_absolute_url(), **BROWSER)

        self.assertEqual(self.countries(), [])

    def test_cloudflare_s_unknown_and_tor_markers_are_ignored(self):
        for code in ("XX", "T1"):
            with self.subTest(code=code):
                self.client.get(self.post.get_absolute_url(), **BROWSER,
                                HTTP_CF_IPCOUNTRY=code)

        self.assertEqual(self.countries(), [])

    def test_a_malformed_code_is_ignored(self):
        self.client.get(self.post.get_absolute_url(), **BROWSER,
                        HTTP_CF_IPCOUNTRY="not-a-country")

        self.assertEqual(self.countries(), [])


class StatsDiscoverabilityTests(TestCase):
    """The owner has to be able to find a page that 404s when signed out.

    Returning 404 rather than redirecting to the login form is deliberate —
    a redirect confirms the page exists — but it leaves the owner unable to
    tell a wrong address from a missing session. The admin carries the link.
    """

    def test_a_signed_in_owner_is_given_the_link(self):
        staff = get_user_model().objects.create_user(
            "suresh", password="x", is_staff=True, is_superuser=True
        )
        self.client.force_login(staff)

        response = self.client.get(reverse("admin:index"))

        self.assertContains(response, reverse("stats"))

    def test_the_login_page_does_not_advertise_it(self):
        # Anyone can reach the admin login form; it must not hint that the
        # stats page is there.
        response = self.client.get(reverse("admin:login"))

        self.assertNotContains(response, reverse("stats"))

    def test_the_admin_home_page_shows_a_panel_for_it(self):
        # The header link was too easy to miss.
        staff = get_user_model().objects.create_user(
            "owner", password="x", is_staff=True, is_superuser=True
        )
        self.client.force_login(staff)

        response = self.client.get(reverse("admin:index"))

        self.assertContains(response, "Readership")
        self.assertContains(response, "Open stats")

    def test_the_rest_of_the_admin_home_page_survives(self):
        # block.super, not a replacement: the model lists have to stay.
        staff = get_user_model().objects.create_user(
            "owner2", password="x", is_staff=True, is_superuser=True
        )
        self.client.force_login(staff)

        response = self.client.get(reverse("admin:index"))

        self.assertContains(response, "Posts")
        self.assertContains(response, "Comments")


class AcceptHeaderTests(TestCase):
    """A browser asking for a page says so; a scraper usually does not.

    Plenty of scrapers now copy a Chrome user agent, so the user-agent list
    alone stopped being enough. They still tend to send "*/*", because they
    are fetching bytes rather than rendering a page.
    """

    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")

    def counted(self):
        return DailyCount.objects.filter(kind=DailyCount.PAGE).exists()

    def test_a_browser_asking_for_html_is_counted(self):
        self.client.get(self.post.get_absolute_url(), **BROWSER)

        self.assertTrue(self.counted())

    def test_a_chrome_user_agent_asking_for_anything_is_not(self):
        self.client.get(self.post.get_absolute_url(),
                        HTTP_USER_AGENT=HUMAN, HTTP_ACCEPT="*/*")

        self.assertFalse(self.counted())

    def test_a_missing_accept_header_is_not(self):
        self.client.get(self.post.get_absolute_url(), HTTP_USER_AGENT=HUMAN)

        self.assertFalse(self.counted())


class WiderBotFilterTests(TestCase):
    """The agents added after the first month of real numbers."""

    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")

    def counted(self):
        return DailyCount.objects.filter(kind=DailyCount.PAGE).exists()

    def test_link_preview_fetchers_are_not_readers(self):
        # These fetch a page when somebody pastes the link into a chat.
        for agent in ("facebookexternalhit/1.1", "WhatsApp/2.23", "Embedly/0.2"):
            with self.subTest(agent=agent):
                DailyCount.objects.all().delete()
                self.client.get(self.post.get_absolute_url(),
                                HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT=agent)
                self.assertFalse(self.counted())

    def test_http_libraries_are_not_readers(self):
        for agent in ("axios/1.6.0", "okhttp/4.9", "node-fetch/3", "Scrapy/2.11"):
            with self.subTest(agent=agent):
                DailyCount.objects.all().delete()
                self.client.get(self.post.get_absolute_url(),
                                HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT=agent)
                self.assertFalse(self.counted())

    def test_auditing_tools_are_not_readers(self):
        for agent in ("Chrome-Lighthouse", "GTmetrix", "Playwright/1.4"):
            with self.subTest(agent=agent):
                DailyCount.objects.all().delete()
                self.client.get(self.post.get_absolute_url(),
                                HTTP_ACCEPT=ACCEPT, HTTP_USER_AGENT=agent)
                self.assertFalse(self.counted())

    def test_a_real_browser_still_gets_through_all_of_it(self):
        # The point of a filter is what it lets past.
        self.client.get(self.post.get_absolute_url(), **BROWSER)

        self.assertTrue(self.counted())
