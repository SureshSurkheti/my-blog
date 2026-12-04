from django.conf import settings
from django.utils import timezone
from django.utils.functional import SimpleLazyObject

from . import seo
from .models import Post, Tag


def _new_post_id():
    """The post that should wear the "New" badge, or None.

    Only the newest one, and only while it is actually new: a badge still
    claiming novelty for something written eighteen months ago says nothing
    except that nobody maintains the site. The window is a setting so the
    claim can be made longer or shorter without touching a template.
    """
    days = settings.BLOG_SETTINGS["new_badge_days"]
    if not days:
        return None

    newest = Post.objects.published().only("id", "published_at").first()
    if not newest:
        return None

    age = timezone.now() - newest.published_at
    return newest.id if age.days < days else None


def blog_settings(request):
    """Site identity and the tag list, available to every template."""
    return {
        "blog": settings.BLOG_SETTINGS,
        "all_tags": Tag.objects.all(),
        "social_links": settings.SOCIAL_LINKS,
        "author_site": settings.AUTHOR_SITE,
        # Lazy: the query runs only on pages whose templates actually ask,
        # which is the ones that draw post cards. Every other page pays
        # nothing for it.
        "new_post_id": SimpleLazyObject(_new_post_id),
        # The one inline script in the head carries this, so the policy can
        # refuse every other inline script.
        "csp_nonce": getattr(request, "csp_nonce", ""),
        # A default so every page carries complete tags; views that know more
        # about the page pass their own `seo` and shadow this.
        "seo": seo.build(request),
    }
