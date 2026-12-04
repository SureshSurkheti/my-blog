"""The two gaps a deployment check cannot see: a CSP, and a login limit."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .factories import make_post


def with_limit(limit, window=900):
    return override_settings(BLOG_SETTINGS={
        **settings.BLOG_SETTINGS,
        "login_attempt_limit": limit,
        "login_attempt_window": window,
    })


class ContentSecurityPolicyTests(TestCase):
    def setUp(self):
        self.post = make_post("Beppu", slug="beppu")

    def policy(self, path="/"):
        return self.client.get(path).get("Content-Security-Policy", "")

    def test_a_public_page_carries_a_policy(self):
        self.assertIn("default-src 'self'", self.policy())

    def test_scripts_are_not_allowed_inline_without_the_nonce(self):
        # 'unsafe-inline' would let an injected script run, which is the one
        # thing this is here to stop.
        policy = self.policy()

        self.assertIn("script-src 'self' 'nonce-", policy)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", policy)

    def test_the_inline_script_carries_the_matching_nonce(self):
        response = self.client.get("/")
        policy = response["Content-Security-Policy"]
        nonce = policy.split("'nonce-")[1].split("'")[0]

        self.assertIn(f'nonce="{nonce}"', response.content.decode())

    def test_the_nonce_changes_every_time(self):
        # A fixed nonce is the same as no nonce.
        first = self.policy().split("'nonce-")[1].split("'")[0]
        second = self.policy().split("'nonce-")[1].split("'")[0]

        self.assertNotEqual(first, second)

    def test_the_photographs_host_is_allowed_and_nothing_else_is(self):
        policy = self.policy()

        self.assertIn("img-src 'self' https://res.cloudinary.com data:", policy)

    def test_the_page_cannot_be_framed_or_post_elsewhere(self):
        policy = self.policy()

        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn("form-action 'self'", policy)

    def test_the_admin_is_left_alone(self):
        """Django's admin ships its own inline scripts and styles.

        A policy strict enough to be worth having would break it, and it is
        staff-only behind a password, so it keeps the headers that already
        cover it rather than a policy that would have to be loosened until it
        meant nothing.
        """
        response = self.client.get(reverse("admin:login"))

        self.assertNotIn("Content-Security-Policy", response)

    def test_hardware_is_denied_everywhere(self):
        for path in ("/", reverse("admin:login")):
            with self.subTest(path=path):
                policy = self.client.get(path)["Permissions-Policy"]
                self.assertIn("camera=()", policy)
                self.assertIn("geolocation=()", policy)


class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        get_user_model().objects.create_user(
            "suresh", password="a-long-real-passphrase", is_staff=True, is_superuser=True
        )

    def attempt(self, password="wrong"):
        return self.client.post(
            "/admin/login/",
            {"username": "suresh", "password": password, "next": "/admin/"},
        )

    @with_limit(3)
    def test_guessing_is_allowed_up_to_the_limit(self):
        for _ in range(3):
            self.assertEqual(self.attempt().status_code, 200)

    @with_limit(3)
    def test_and_then_turned_away(self):
        for _ in range(3):
            self.attempt()

        response = self.attempt()

        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    @with_limit(3)
    def test_the_right_password_is_refused_too_once_blocked(self):
        # Otherwise the limit is no limit: a guesser who happens to get it
        # right on the next try walks straight in.
        for _ in range(3):
            self.attempt()

        self.assertEqual(self.attempt("a-long-real-passphrase").status_code, 429)

    @with_limit(5)
    def test_signing_in_successfully_clears_the_count(self):
        self.attempt()
        self.attempt()

        self.client.post("/admin/login/", {
            "username": "suresh", "password": "a-long-real-passphrase", "next": "/admin/",
        })

        for _ in range(5):
            self.assertNotEqual(self.attempt().status_code, 429)

    @with_limit(3)
    def test_another_address_is_not_punished_for_the_first(self):
        for _ in range(4):
            self.attempt()

        other = self.client.post(
            "/admin/login/",
            {"username": "suresh", "password": "wrong", "next": "/admin/"},
            HTTP_X_FORWARDED_FOR="203.0.113.9",
        )

        self.assertEqual(other.status_code, 200)

    @with_limit(3)
    def test_reading_the_blog_is_never_throttled(self):
        post = make_post("Beppu", slug="beppu")
        for _ in range(10):
            self.attempt()

        self.assertEqual(self.client.get(post.get_absolute_url()).status_code, 200)

    @with_limit(0)
    def test_zero_switches_it_off(self):
        for _ in range(12):
            self.assertEqual(self.attempt().status_code, 200)
