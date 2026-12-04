"""
Django settings for my_site.

Values that differ between machines or must stay secret are read from the
environment (see ``.env.example``). Everything else is a project decision and
lives here in version control.
"""

from pathlib import Path

import environ
from django.contrib.staticfiles.storage import ManifestStaticFilesStorage

from .social import build_social_links


class SilentManifestStaticFilesStorage(ManifestStaticFilesStorage):
    manifest_strict = False

    def hashed_name(self, name, content=None, filename=None):
        try:
            return super().hashed_name(name, content, filename)
        except ValueError:
            # A referenced asset (e.g. an admin CSS background-image) doesn't
            # exist on disk. Don't fail the whole build over it — just keep
            # the original, unhashed filename for that one reference.
            return name


BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, ["127.0.0.1", "localhost"]),
    SECRET_KEY=(str, ""),
)
# overwrite=True matters for `runserver`: the autoreloader re-executes the
# process with the parent's environment, which already holds whatever the
# previous read injected. Without it, django-environ's setdefault semantics
# keep those stale values and edits to .env appear to do nothing until a full
# manual restart. .env is git-ignored, so production supplies real environment
# variables and ships no file for this to override.
environ.Env.read_env(BASE_DIR / ".env", overwrite=True)

DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")

# In DEBUG an ephemeral key is fine; a real deployment must supply its own.
SECRET_KEY = env("SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        from django.core.management.utils import get_random_secret_key

        SECRET_KEY = get_random_secret_key()
    else:
        raise environ.ImproperlyConfigured(
            "SECRET_KEY must be set in the environment when DEBUG is off."
        )


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "cloudinary_storage",
    "django.contrib.staticfiles",
    "cloudinary",
    "blog",
    "django.contrib.sitemaps",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Sets the nonce before any view runs, and the headers on the way out.
    "blog.security.SecurityHeadersMiddleware",
    # After AuthenticationMiddleware, so it can see whether the sign-in it is
    # watching actually succeeded.
    "blog.security.AdminLoginThrottleMiddleware",
    # Last, so it sees the finished response and never delays it. It also
    # needs AuthenticationMiddleware above it to skip the owner's own reads.
    "blog.analytics.AnalyticsMiddleware",
]

ROOT_URLCONF = "my_site.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "my_site.wsgi.application"
ASGI_APPLICATION = "my_site.asgi.application"


# Database

def reuse_connections(config, max_age):
    """Hold a remote database connection open across requests.

    Postgres lives in another data centre — Neon, not Render — so opening a
    connection per request costs a TCP round trip and a TLS handshake before a
    page can begin its first query. The health check is one cheap statement
    that avoids handing a view a connection the server has quietly dropped,
    which is the usual price of keeping them.

    SQLite is left alone: the file is local, there is nothing to hold open,
    and a persistent connection only complicates test teardown.

    None of this touches the free tier's 50-second wake from sleep. That is
    the container starting, long before Django exists.
    """
    if "sqlite" in config["ENGINE"]:
        return config

    config["CONN_MAX_AGE"] = max_age
    config["CONN_HEALTH_CHECKS"] = True
    return config


DATABASES = {
    "default": reuse_connections(
        env.db_url("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
        env.int("CONN_MAX_AGE", default=600),
    )
}


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# Internationalization

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", default="UTC")
USE_I18N = True
USE_TZ = True


# Static files and uploads

# Static files and uploads

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

# Uploads go to Cloudinary only when it is actually configured. Naming the
# backend unconditionally made the whole project unusable without credentials:
# django-cloudinary-storage raises ImproperlyConfigured at import time, so
# local development and every test touching an image died on it.
USE_CLOUDINARY = bool(env("CLOUDINARY_URL", default=""))

STORAGES = {
    "default": {
        "BACKEND": "cloudinary_storage.storage.MediaCloudinaryStorage"
        if USE_CLOUDINARY
        else "django.core.files.storage.FileSystemStorage"
    },
    "staticfiles": {
        "BACKEND": "my_site.settings.SilentManifestStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

# django-cloudinary-storage still reads this older setting name.
STATICFILES_STORAGE = STORAGES["staticfiles"]["BACKEND"]

# Configurable so a throwaway/demo run can be pointed at a scratch directory
# instead of writing into (or cleaning up) the real uploads.
MEDIA_ROOT = env("MEDIA_ROOT", default=str(BASE_DIR / "uploads"))
MEDIA_URL = "files/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

TEST_RUNNER = "my_site.test_runner.QuietTestRunner"


# Blog-specific settings, surfaced to templates by blog.context_processors

BLOG_SETTINGS = {
    "title": env("BLOG_TITLE", default="Suresh's Blog"),
    "description": env(
        "BLOG_DESCRIPTION",
        default="A software engineer in Japan, writing about the places I visit.",
    ),
    # What the homepage calls itself in <title> and og:title, which is not the
    # same job as the name in the header. The header has to stay short enough
    # not to truncate on a phone; this has to contain the words someone would
    # actually type. "Suresh's Blog" contains neither "Surkheti" nor "travel",
    # so a search for either had nothing here to match.
    # How long the newest post keeps its "New" badge. 0 turns the badge off.
    # Ninety days suits a blog that is written when there is something to say,
    # rather than to a schedule; a shorter window would leave it dark for most
    # of the year and look broken.
    "new_badge_days": env.int("BLOG_NEW_BADGE_DAYS", default=90),
    # Shown on /contact when set. Left empty the page falls back to the social
    # links, which are public already. Deliberately not defaulted to the
    # author record's address: that one is private, and a page is not.
    "contact_email": env("BLOG_CONTACT_EMAIL", default=""),
    # Failed admin sign-ins allowed from one address before it is turned away.
    # 0 switches the limit off.
    "login_attempt_limit": env.int("BLOG_LOGIN_ATTEMPT_LIMIT", default=8),
    "login_attempt_window": env.int("BLOG_LOGIN_ATTEMPT_WINDOW", default=900),
    "seo_title": env(
        "BLOG_SEO_TITLE",
        default="Suresh Surkheti's Blog — Travel writing from Kyushu, Japan",
    ),
    "posts_per_page": env.int("BLOG_POSTS_PER_PAGE", default=6),
    "latest_posts_count": env.int("BLOG_LATEST_POSTS_COUNT", default=6),
}

TEMPLATES[0]["OPTIONS"]["context_processors"].append(
    "blog.context_processors.blog_settings"
)

# Social profiles shown in the footer and the homepage bio. Anything not set in
# the environment is simply absent.
SOCIAL_LINKS = build_social_links(env)

# The author's own site, if they have one elsewhere. Rendered as a plain link in
# the About section, and — more importantly — declared in the structured data so
# search engines can tie this blog and that site to one person rather than
# treating them as two unrelated strangers who happen to share a name.
AUTHOR_SITE = {
    "name": env("AUTHOR_NAME", default="Suresh Surkheti"),
    "url": env("AUTHOR_WEBSITE", default="").strip(),
}


# Uploaded images are re-encoded on save (see blog/imaging.py). 1600px is
# ample for a full-width photo on this layout; raise it only if you need to.

IMAGE_UPLOAD = {
    "max_dimension": env.int("IMAGE_MAX_DIMENSION", default=1600),
    "jpeg_quality": env.int("IMAGE_JPEG_QUALITY", default=80),
    # Width of the small variant offered to cards and gallery tiles. 800 covers
    # a ~400px slot on a 2x screen, which is what those layouts actually use.
    "thumbnail_width": env.int("IMAGE_THUMBNAIL_WIDTH", default=800),
    # Every width offered in srcset. The browser picks the smallest candidate
    # that still covers the slot, so the gaps matter: with only 800 and the
    # 1600 original, a phone at 3x needs ~1085px, finds nothing between them
    # and downloads the full-size file. 1200 catches exactly that case, and
    # 400 serves the small cards on a 1x screen.
    "srcset_widths": [400, 800, 1200],
}


# Security. The HTTPS-dependent settings are only switched on outside DEBUG so
# that local development over plain HTTP keeps working.

X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True

if not DEBUG:
    # Fly, Railway, Render and every other managed host terminate TLS at a
    # proxy and forward plain HTTP. Without this Django never sees a secure
    # request, so SECURE_SSL_REDIRECT below redirects to HTTPS forever — the
    # site answers every request with a redirect loop.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])


LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "{levelname} {asctime} {name} {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}
