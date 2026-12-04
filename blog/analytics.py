"""Counting what gets read, without a third party and without cookies.

Render's dashboard reports CPU, memory and bandwidth — how hard the server is
working, not which post anybody read. Google Search Console answers who
arrived from a search, but says nothing about the rest.

This counts page views in the site's own database. There is no client-side
script, so it costs the reader nothing and cannot be blocked; nothing
identifies a person, so there is no cookie banner to add and no data to leak.

What it gives up in exchange is unique visitors: without a cookie or a
fingerprint, ten views are ten views whether that is ten people or one person
reloading. For a blog this size that is the right trade.

Rows are aggregated per day rather than stored per request, so the table
grows by the number of pages read in a day, not the number of reads — about
five thousand rows a year at this size rather than one per visit.
"""

from urllib.parse import urlparse

from django.db.models import F
from django.utils import timezone

# Paths that are not reading. /admin is work, /static and /files are assets,
# and the rest are either machine-facing or the owner's own tools.
IGNORED_PREFIXES = (
    "/admin",
    "/static",
    "/files",
    "/favicon",
    "/robots.txt",
    "/sitemap.xml",
    "/feed",
    "/site.webmanifest",
    "/stats",
)

# The keep-alive pings would otherwise be the most popular page on the site.
# The rest are HTTP libraries, uptime services, link-preview fetchers and
# performance tools — none of them anybody reading.
#
# This list earns its keep: the first month of real numbers was a third
# homepage hits, had no referrer at all, and came mostly from the largest
# datacentre regions, which is the shape of automated traffic rather than of
# people.
IGNORED_AGENTS = (
    # Keeping the site awake
    "keep-awake-worker",
    "uptimerobot",
    "pingdom",
    "better uptime",
    "betteruptime",
    "statuscake",
    "site24x7",
    "uptime-kuma",
    # HTTP libraries and scrapers
    "curl/",
    "wget",
    "python-requests",
    "go-http-client",
    "node-fetch",
    "axios",
    "okhttp",
    "java/",
    "libwww",
    "httpclient",
    "scrapy",
    "guzzle",
    "postman",
    # Headless browsers and auditing tools
    "headlesschrome",
    "phantomjs",
    "puppeteer",
    "playwright",
    "lighthouse",
    "gtmetrix",
    "pagespeed",
    # Link previews. These fetch a page when somebody pastes a link into a
    # chat; useful, but not a reader.
    "facebookexternalhit",
    "whatsapp",
    "embedly",
    "iframely",
    "skypeuripreview",
    "vkshare",
    "quora link preview",
    # Scanners
    "zgrab",
    "masscan",
    "censys",
    "expanse",
)

# Search engines are not readers either, but they are worth separating from
# the noise above rather than pretending they do not exist. Most crawlers,
# including the newer model-training ones, name themselves in one of these
# ways; the few that do not are caught by IGNORED_AGENTS above.
CRAWLER_HINTS = (
    "bot",
    "crawler",
    "spider",
    "slurp",
    "bingpreview",
    "ia_archiver",
    "qwantify",
    "barkrowler",
)


def should_count(request, response):
    """True when this looks like a person reading a page of the site."""
    if request.method != "GET" or response.status_code != 200:
        return False

    if not response.get("Content-Type", "").startswith("text/html"):
        return False

    path = request.path
    if any(path.startswith(prefix) for prefix in IGNORED_PREFIXES):
        return False

    agent = request.META.get("HTTP_USER_AGENT", "").lower()
    if not agent:
        return False
    if any(hint in agent for hint in IGNORED_AGENTS):
        return False
    if any(hint in agent for hint in CRAWLER_HINTS):
        return False

    # A browser asking for a page says so: its Accept header lists text/html
    # ahead of everything else. Scrapers that copy a Chrome user agent
    # usually still send "*/*", because they are not rendering anything.
    # Browsers that strip other headers for privacy keep this one — it is
    # what tells the server which format to send.
    if "text/html" not in request.META.get("HTTP_ACCEPT", ""):
        return False

    # Staff reading their own site would otherwise dominate the numbers.
    user = getattr(request, "user", None)
    return not (user and user.is_authenticated and user.is_staff)


def referrer_host(request):
    """The site a reader arrived from, or None for a direct visit.

    Only the host is kept. The full URL can carry search terms and session
    identifiers, and none of that is needed to know that Google sent someone.
    """
    referrer = request.META.get("HTTP_REFERER", "")
    if not referrer:
        return None
    host = (urlparse(referrer).hostname or "").lower()
    if not host or host.endswith("sureshsurkheti.com"):
        return None  # moving around the site is not a referral
    return host[:120]


# Two-letter country code, set by Cloudflare, which sits in front of Render.
# Whether it reaches the application is the host's choice, so this is read
# defensively: no header simply means no country breakdown, not an error.
COUNTRY_HEADER = "HTTP_CF_IPCOUNTRY"


def country_of(request):
    code = (request.META.get(COUNTRY_HEADER) or "").strip().upper()
    # XX is Cloudflare's "unknown", T1 is Tor.
    if len(code) != 2 or code in {"XX", "T1"}:
        return None
    return code


def device_of(request):
    """Roughly what kind of screen this is, from the user agent alone.

    Deliberately crude. The question worth answering is whether the site is
    being read on a phone — which decides where the design effort goes — and
    that needs three buckets, not a device database.
    """
    agent = request.META.get("HTTP_USER_AGENT", "").lower()
    if "ipad" in agent or ("android" in agent and "mobile" not in agent):
        return "tablet"
    if "mobi" in agent or "iphone" in agent or "android" in agent:
        return "mobile"
    return "desktop"


def record(request, response):
    """Add one to today's count for this page, and for where it came from."""
    from blog.models import DailyCount  # imported late: models import settings

    if not should_count(request, response):
        return

    today = timezone.localdate()
    _bump(DailyCount.PAGE, request.path[:200], today)

    host = referrer_host(request)
    if host:
        _bump(DailyCount.REFERRER, host, today)

    country = country_of(request)
    if country:
        _bump(DailyCount.COUNTRY, country, today)

    _bump(DailyCount.DEVICE, device_of(request), today)


def _bump(kind, key, day):
    from blog.models import DailyCount

    # UPDATE first: the row exists on every view but the first, so this is one
    # statement in the common case and never reads before writing.
    updated = DailyCount.objects.filter(kind=kind, key=key, day=day).update(
        views=F("views") + 1
    )
    if not updated:
        DailyCount.objects.get_or_create(
            kind=kind, key=key, day=day, defaults={"views": 1}
        )


class AnalyticsMiddleware:
    """Counts after the response is built, so it never delays the page.

    A failure here must never cost a reader the page they asked for, so
    anything that goes wrong is swallowed: a missing count is not worth a 500.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            record(request, response)
        except Exception:  # noqa: BLE001 - a counter must not break the site
            pass
        return response
