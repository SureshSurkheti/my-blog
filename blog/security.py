"""Two defences the framework does not provide: a CSP, and a login limit.

Neither replaces the basics already in place — HTTPS everywhere, HSTS,
nosniff, DENY framing, a sanitiser on anything a reader can submit. These
cover the two gaps a deployment check cannot see.
"""

import secrets
import time

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.utils.deprecation import MiddlewareMixin

# A nonce per response, so the one inline script in the head can run and
# nothing else can. The alternative, 'unsafe-inline', would let any script an
# attacker managed to inject run too, which is the thing a CSP is for.
#
# style-src keeps 'unsafe-inline' because the templates set object-position on
# pictures through a style attribute; that is a far smaller door than scripts.
#
# Cloudinary is named because that is where the photographs come from. If the
# site ever loads anything else from elsewhere, this is the line that has to
# say so, which is the point.
CSP_TEMPLATE = (
    "default-src 'self'; "
    "script-src 'self' 'nonce-{nonce}'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' https://res.cloudinary.com data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "object-src 'none'"
)

# Django's own admin ships inline scripts and styles of its own, and a policy
# strict enough to be worth having would break it. It is staff-only and behind
# a password, so it is left to the headers that already cover it.
CSP_EXEMPT_PREFIXES = ("/admin",)

PERMISSIONS_POLICY = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
    "magnetometer=(), microphone=(), payment=(), usb=()"
)


class SecurityHeadersMiddleware(MiddlewareMixin):
    def process_request(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)

    def process_response(self, request, response):
        response.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        if request.path.startswith(CSP_EXEMPT_PREFIXES):
            return response
        nonce = getattr(request, "csp_nonce", None)
        if nonce:
            response.setdefault(
                "Content-Security-Policy", CSP_TEMPLATE.format(nonce=nonce)
            )
        return response


# --------------------------------------------------------------------------
# Login throttling.
#
# /admin/ is the first address every scanner tries, and Django will happily
# check an unlimited number of guesses. A long passphrase already makes brute
# force impractical; this makes it pointless, and costs nothing when nobody is
# attacking.
#
# Counted in the cache rather than the database: a wrong password should not
# cost a write, or the lockout becomes its own denial of service. The default
# cache is per-process, so with more than one worker an attacker gets the
# allowance once per worker — still a hard ceiling, just a higher one. Point
# CACHES at something shared and it becomes exact.
# --------------------------------------------------------------------------
LOGIN_PATH = "/admin/login/"


def _client_ip(request):
    # Render sits behind a proxy, so REMOTE_ADDR is the proxy. The first entry
    # of X-Forwarded-For is the client as the edge saw it.
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    return request.META.get("REMOTE_ADDR", "")[:45]


class AdminLoginThrottleMiddleware(MiddlewareMixin):
    def process_request(self, request):
        if request.method != "POST" or request.path != LOGIN_PATH:
            return None

        limit = settings.BLOG_SETTINGS["login_attempt_limit"]
        if not limit:
            return None

        key = f"login-attempts:{_client_ip(request)}"
        attempts = cache.get(key) or 0
        if attempts >= limit:
            # 429 rather than a login page: it tells an honest person what has
            # happened, and tells a script to stop.
            response = HttpResponse(
                "Too many sign-in attempts. Try again later.",
                status=429,
                content_type="text/plain",
            )
            response["Retry-After"] = str(
                settings.BLOG_SETTINGS["login_attempt_window"]
            )
            return response
        return None

    def process_response(self, request, response):
        if request.method != "POST" or request.path != LOGIN_PATH:
            return response

        limit = settings.BLOG_SETTINGS["login_attempt_limit"]
        if not limit:
            return response

        key = f"login-attempts:{_client_ip(request)}"
        if getattr(request, "user", None) and request.user.is_authenticated:
            # Signed in: forget the failures that came before.
            cache.delete(key)
            return response

        # A failed sign-in renders the form again; a successful one redirects.
        if response.status_code == 200:
            window = settings.BLOG_SETTINGS["login_attempt_window"]
            cache.set(key, (cache.get(key) or 0) + 1, window)
        return response
