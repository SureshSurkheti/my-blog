"""The admin action that empties a post's pictures out."""

import shutil
import tempfile

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings

from blog.admin import PostAdmin, remove_borrowed_photographs
from blog.models import Post, PostImage

from .factories import make_gallery_image, make_image_file, make_post

MEDIA_ROOT = tempfile.mkdtemp(prefix="blog-remove-photos-")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class RemoveBorrowedPhotographsTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.post = make_post("Beppu", slug="beppu", image=make_image_file("beppu.jpg"))
        make_gallery_image(self.post, caption="Steam")
        make_gallery_image(self.post, caption="A bath")
        self.keeper = make_post("Mine", slug="mine", image=make_image_file("mine.jpg"))

        self.admin = PostAdmin(Post, AdminSite())
        request = RequestFactory().post("/admin/blog/post/")
        request.user = get_user_model().objects.create_user(
            "owner", password="x", is_staff=True, is_superuser=True
        )
        # message_user needs somewhere to put the message.
        from django.contrib.messages.storage.fallback import FallbackStorage

        setattr(request, "session", {})
        setattr(request, "_messages", FallbackStorage(request))
        self.request = request

    def run_action(self, queryset):
        remove_borrowed_photographs(self.admin, self.request, queryset)

    def test_the_header_picture_goes(self):
        self.run_action(Post.objects.filter(pk=self.post.pk))
        self.post.refresh_from_db()

        self.assertFalse(self.post.image)

    def test_the_gallery_goes(self):
        self.run_action(Post.objects.filter(pk=self.post.pk))

        self.assertEqual(PostImage.objects.filter(post=self.post).count(), 0)

    def test_the_writing_is_untouched(self):
        before = self.post.content
        self.run_action(Post.objects.filter(pk=self.post.pk))
        self.post.refresh_from_db()

        self.assertEqual(self.post.content, before)
        self.assertEqual(self.post.title, "Beppu")
        self.assertEqual(self.post.status, Post.Status.PUBLISHED)

    def test_posts_that_were_not_chosen_keep_everything(self):
        # The whole point of an action over a command: it does what was
        # selected and nothing else.
        self.run_action(Post.objects.filter(pk=self.post.pk))
        self.keeper.refresh_from_db()

        self.assertTrue(self.keeper.image)

    def test_a_post_with_no_picture_is_not_an_error(self):
        bare = make_post("Words only", slug="words-only")

        self.run_action(Post.objects.filter(pk=bare.pk))

        self.assertFalse(bare.image)

    def test_it_says_what_it_did(self):
        self.run_action(Post.objects.filter(pk=self.post.pk))
        messages = list(self.request._messages)

        self.assertIn("1 header picture", str(messages[0]))
        self.assertIn("2 gallery picture", str(messages[0]))

    def test_the_action_is_offered_in_the_admin(self):
        self.assertIn(remove_borrowed_photographs, self.admin.actions)
