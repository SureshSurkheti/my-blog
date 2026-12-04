"""The "New" marker on the most recent post."""

import re
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from blog.context_processors import _new_post_id

from .factories import make_future_post, make_post, make_tag


def with_window(days):
    return override_settings(BLOG_SETTINGS={**settings.BLOG_SETTINGS, "new_badge_days": days})


class WhichPostIsNewTests(TestCase):
    def test_the_most_recent_post_is_the_new_one(self):
        make_post("Older", slug="older")
        newest = make_post("Newest", slug="newest")

        self.assertEqual(_new_post_id(), newest.id)

    def test_only_one_post_is_ever_new(self):
        for n in range(4):
            make_post(f"Post {n}", slug=f"post-{n}")

        body = self.client.get(reverse("posts-page")).content.decode()

        self.assertEqual(body.count("post__badge"), 1)

    def test_a_draft_is_not_the_newest_post(self):
        published = make_post("Published", slug="published")
        make_post("Draft", slug="draft", published=False)

        self.assertEqual(_new_post_id(), published.id)

    def test_a_scheduled_post_does_not_claim_it_early(self):
        published = make_post("Published", slug="published")
        make_future_post("Next week", slug="next-week")

        self.assertEqual(_new_post_id(), published.id)

    def test_an_empty_blog_has_no_new_post(self):
        self.assertIsNone(_new_post_id())


class StalenessTests(TestCase):
    @with_window(90)
    def test_a_recent_post_wears_the_badge(self):
        post = make_post("Recent", slug="recent")
        post.published_at = timezone.now() - timedelta(days=10)
        post.save()

        self.assertEqual(_new_post_id(), post.id)

    @with_window(90)
    def test_an_old_post_does_not_keep_claiming_to_be_new(self):
        # A badge still saying "New" about something written eighteen months
        # ago says only that nobody maintains the site.
        post = make_post("Ancient", slug="ancient")
        post.published_at = timezone.now() - timedelta(days=400)
        post.save()

        self.assertIsNone(_new_post_id())

    @with_window(90)
    def test_the_boundary_is_the_window_itself(self):
        post = make_post("Edge", slug="edge")
        post.published_at = timezone.now() - timedelta(days=89, hours=23)
        post.save()
        self.assertEqual(_new_post_id(), post.id)

        post.published_at = timezone.now() - timedelta(days=91)
        post.save()
        self.assertIsNone(_new_post_id())

    @with_window(0)
    def test_zero_turns_the_badge_off_entirely(self):
        make_post("Recent", slug="recent")

        self.assertIsNone(_new_post_id())


class BadgeMarkupTests(TestCase):
    def setUp(self):
        self.newest = make_post("Newest", slug="newest")
        make_post("Older", slug="older")

    def test_it_shows_on_the_home_page(self):
        self.assertContains(self.client.get(reverse("starting-page")), "post__badge")

    def test_it_shows_on_the_archive(self):
        self.assertContains(self.client.get(reverse("posts-page")), "post__badge")

    def test_it_sits_outside_the_card_s_link(self):
        """Inside the anchor it would be read as part of the link's name.

        A screen reader would announce "New Newest" as the destination, which
        is not what the link is called.
        """
        body = self.client.get(reverse("posts-page")).content.decode()
        card = body[body.index("post__badge") :]
        card = card[: card.index("</article>")]

        self.assertLess(card.index("post__badge"), card.index("<a href="))

    def test_the_word_alone_is_not_the_whole_story_for_a_screen_reader(self):
        # "New", floating next to a heading, means nothing if you cannot see
        # where it is sitting.
        body = self.client.get(reverse("posts-page")).content.decode()

        self.assertIn("Newest post", body)

    def test_it_does_not_swallow_clicks_meant_for_the_card(self):
        css = (Path(settings.BASE_DIR) / "blog" / "static" / "blog" / "post.css").read_text()
        rule = css[css.index(".post__badge {") :]

        self.assertIn("pointer-events: none", rule[: rule.index("}")])

    def test_white_on_the_badge_is_readable(self):
        # Bold 12px is not "large text", so it needs the full 4.5:1.
        css = (Path(settings.BASE_DIR) / "static" / "app.css").read_text()
        start = css.index(":root {")
        tokens = dict(re.findall(r"(--[a-z-]+):\s*(#[0-9a-fA-F]{6})",
                                 css[start : css.index("\n}", start)]))

        def lum(value):
            channels = [int(value.lstrip("#")[i:i+2], 16) / 255 for i in (0, 2, 4)]
            adj = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                   for c in channels]
            return 0.2126 * adj[0] + 0.7152 * adj[1] + 0.0722 * adj[2]

        background = lum(tokens["--pink-deep"])
        ratio = (1.0 + 0.05) / (background + 0.05)

        self.assertGreaterEqual(ratio, 4.5)


class BadgeCostTests(TestCase):
    def test_a_page_with_no_cards_never_runs_the_query(self):
        """The context processor runs everywhere; the query must not.

        SimpleLazyObject defers it until a template actually asks, so pages
        that draw no post cards pay nothing.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        make_post("Something", slug="something")
        make_tag("Onsen")

        # The privacy page, not the credits page: credits now queries posts
        # of its own, to list only photographs still on the site, so it can no
        # longer stand in for "a page that touches no posts".
        with CaptureQueriesContext(connection) as captured:
            self.client.get(reverse("privacy-page"))

        ordered = [q["sql"] for q in captured.captured_queries
                   if "blog_post" in q["sql"] and "published_at" in q["sql"]]
        self.assertEqual(ordered, [])
