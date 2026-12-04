"""About, contact and privacy — the pages a site is expected to have."""

from django.test import TestCase
from django.urls import reverse

PAGES = ["about-page", "contact-page", "privacy-page"]


class StaticPageTests(TestCase):
    def test_each_page_loads(self):
        for name in PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_each_is_linked_from_every_page(self):
        body = self.client.get("/").content.decode()
        footer = body[body.index("site-footer") :]

        for name in PAGES:
            with self.subTest(page=name):
                self.assertIn(reverse(name), footer)

    def test_each_is_in_the_sitemap(self):
        # Unlike /credits and /stats, these are ordinary pages worth finding.
        body = self.client.get("/sitemap.xml").content.decode()

        for name in PAGES:
            with self.subTest(page=name):
                self.assertIn(reverse(name), body)

    def test_each_carries_its_own_title_and_description(self):
        for name in PAGES:
            with self.subTest(page=name):
                body = self.client.get(reverse(name)).content.decode()
                head = body[: body.index("</head>")]
                self.assertNotIn("<title></title>", head)
                self.assertIn('name="description"', head)

    def test_none_of_them_is_hidden_from_search(self):
        for name in PAGES:
            with self.subTest(page=name):
                self.assertNotContains(self.client.get(reverse(name)), "noindex")


class PrivacyAccuracyTests(TestCase):
    """The page must describe what the code does, not what is conventional."""

    def setUp(self):
        self.body = self.client.get(reverse("privacy-page")).content.decode()

    def test_it_says_there_is_no_third_party_tracker(self):
        # True today: nothing on the site loads an analytics or ad script.
        self.assertIn("No Google Analytics", self.body)

    def test_it_says_a_commenter_s_email_is_not_published(self):
        # Matches the comment form's own promise.
        self.assertIn("never published", self.body)

    def test_it_names_the_three_cookies_that_actually_exist(self):
        for thing in ("Saving a post", "Leaving a comment", "Choosing light"):
            with self.subTest(thing=thing):
                self.assertIn(thing, self.body)

    def test_it_names_the_companies_that_see_traffic(self):
        for host in ("Render", "Neon", "Cloudinary"):
            with self.subTest(host=host):
                self.assertIn(host, self.body)


class ContactPrivacyTests(TestCase):
    def test_no_email_address_is_published_unless_one_is_configured(self):
        """The author's own address must never leak onto a public page.

        BLOG_CONTACT_EMAIL is empty by default, and the page falls back to
        the social links, which are public already.
        """
        body = self.client.get(reverse("contact-page")).content.decode()

        self.assertNotIn("mailto:", body)
        self.assertNotIn("@", body[body.index("<h1>") : body.index("</section>")])
