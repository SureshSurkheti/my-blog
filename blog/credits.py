"""Photo attribution for pictures that are not the site owner's own work.

The seeded posts borrow freely-licensed photographs from Wikimedia Commons.
CC BY and CC BY-SA require credit, but a credit list at the bottom of every
article is noise for a reader — so the credit is collected here and shown on
one page instead, which is a normal and accepted way to satisfy those
licences.

``seed_kyushu`` writes the file; nothing reads it but the credits page.

The page is linked from the footer of every page, because CC BY and CC BY-SA
both require attribution a reader can actually reach and a page linked from
nowhere does not provide it. It stays out of the sitemap and robots.txt: it is
a legal notice rather than something to rank.

The real fix is still to replace these borrowed photographs with the owner's
own. Delete this file at that point and the page empties out on its own.
"""

import json
from pathlib import Path

from django.conf import settings

ATTRIBUTIONS_PATH = settings.BASE_DIR / "blog" / "photo_credits.json"


def load():
    """Every credited photo still on the site, newest post first.

    Returns an empty list when the file is absent, so a blog with only its
    owner's photographs simply has no credits page.

    Filtered against what the database actually holds: once a borrowed
    photograph is replaced with the owner's own, crediting it would be
    claiming an obligation that no longer exists, and would list a picture a
    reader cannot find anywhere on the site.
    """
    if not ATTRIBUTIONS_PATH.exists():
        return []

    entries = json.loads(ATTRIBUTIONS_PATH.read_text())
    rows = [{"file": name, **data} for name, data in entries.items()]
    stored = _stored_filenames()
    rows = [row for row in rows if Path(row["file"]).name in stored
            or Path(row["file"]).stem in stored]
    rows.sort(key=lambda row: (row["post"], row["file"]))
    return rows


def _stored_filenames():
    """The basename of every picture the database still points at.

    Storage renames on upload — Cloudinary drops the extension and adds a
    suffix — so the stem is compared rather than the whole name.
    """
    from blog.models import Post, PostImage

    names = set()
    for value in list(
        Post.objects.exclude(image="").values_list("image", flat=True)
    ) + list(PostImage.objects.values_list("image", flat=True)):
        if value:
            names.add(Path(value).name)
            names.add(Path(value).stem)
    return names


def grouped():
    """The same credits, gathered under the post each picture appears in."""
    groups = {}
    for row in load():
        groups.setdefault((row["post"], row["post_url"]), []).append(row)
    return [
        {"title": title, "url": url, "photos": photos}
        for (title, url), photos in groups.items()
    ]
