"""PWA app-icon rendering (192 / 512) from the current branding assets.

The installed-web-app icon must follow the branding the user actually sees
in the app, not a stale snapshot under /static/img.  Serving the icons from a
dynamic route also keeps them available even when the Docker host's
``static/img`` bind mount is older than the image (the original cause of
404 manifest icons on the production server).

Source priority:
1. a customized app favicon (app_assets/favicon.png != the defaults copy);
2. the uploaded app logo (app_assets/logo_company.jpg);
3. the default favicon/logo;
4. the tracked fallback icons under static/img.
"""

import io
import os
from functools import lru_cache

from PIL import Image

from qp_crm.shared import config

PWA_ICON_SIZES = (192, 512)


def _files_differ(left, right):
    """True when two existing files have different contents."""
    try:
        if os.path.getsize(left) != os.path.getsize(right):
            return True
        with open(left, "rb") as a, open(right, "rb") as b:
            while True:
                chunk_a = a.read(65536)
                chunk_b = b.read(65536)
                if chunk_a != chunk_b:
                    return True
                if not chunk_a:
                    return False
    except OSError:
        return False


def _source_candidates():
    assets = config.APP_ASSETS_DIR
    favicon = os.path.join(assets, "favicon.png")
    default_favicon = os.path.join(assets, "defaults", "favicon.png")
    logo = os.path.join(assets, "logo_company.jpg")
    default_logo = os.path.join(assets, "defaults", "logo_company.jpg")

    candidates = []
    # A deliberately uploaded favicon is the explicit app icon.
    if os.path.exists(favicon) and (
            not os.path.exists(default_favicon)
            or _files_differ(favicon, default_favicon)):
        candidates.append(favicon)
    candidates.append(logo)
    candidates.append(favicon)
    candidates.append(default_logo)
    candidates.append(default_favicon)
    return [path for path in candidates if path and os.path.exists(path)]


def _fallback_icon(size):
    for name in (f"icon-{size}.png", "icon-512.png", "icon-192.png"):
        path = os.path.join(config.STATIC_DIR, "img", name)
        if os.path.exists(path):
            try:
                with open(path, "rb") as handle:
                    return handle.read()
            except OSError:
                pass
    return None


@lru_cache(maxsize=16)
def _render_icon(path, mtime_ns, size):
    """Resize the branding image to a square PNG (cached per file version)."""
    with Image.open(path) as opened:
        opened.load()
        if opened.mode in ("RGBA", "LA") or (
                opened.mode == "P" and "transparency" in opened.info):
            image = opened.convert("RGBA")
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        else:
            image = opened.convert("RGB")
            canvas = Image.new("RGB", (size, size), (255, 255, 255))
        image.thumbnail((size, size), Image.LANCZOS)
        offset = ((size - image.width) // 2, (size - image.height) // 2)
        if image.mode == "RGBA":
            canvas.paste(image, offset, image)
        else:
            canvas.paste(image, offset)
    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


def pwa_icon_bytes(size):
    """PNG bytes for the requested icon size, or None when unavailable."""
    if size not in PWA_ICON_SIZES:
        return None
    for path in _source_candidates():
        try:
            mtime_ns = os.stat(path).st_mtime_ns
            return _render_icon(path, mtime_ns, size)
        except (OSError, ValueError):
            continue
    return _fallback_icon(size)
