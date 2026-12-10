"""
Tagi szablonow panelu INFOBoard.

``{% icon "nazwa" %}`` wstawia ikone SVG (siatka 16, obrys 1.5, kolor z ``currentColor``).
Ikona bez tekstu obok wymaga etykiety: ``{% icon "more" label="Akcje" %}``.
"""
import hashlib
from functools import lru_cache

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.html import format_html

register = template.Library()

ICON_PATHS = {
    "chevron-down": "M4 6.5l4 4 4-4",
    "chevron-left": "M9.5 4l-4 4 4 4",
    "arrow-right": "M3.5 8h9M9 4.5L12.5 8 9 11.5",
    "arrow-left": "M12.5 8h-9M7 4.5L3.5 8 7 11.5",
    "check": "M3.5 8.3l3 3 6-6.6",
    "close": "M4.5 4.5l7 7m0-7l-7 7",
    "alert": "M8 4.2v4.6M8 11.4v.4",
    "info": "M8 7.2v4.4M8 4.4v.4",
    "plus": "M8 3.5v9M3.5 8h9",
    "search": "M7.2 11.9a4.7 4.7 0 1 0 0-9.4 4.7 4.7 0 0 0 0 9.4zM10.6 10.6l3 3",
    "refresh": "M3 8a5 5 0 0 1 8.6-3.4L13 6M13 2.8V6H9.8M13 8a5 5 0 0 1-8.6 3.4L3 10M3 13.2V10h3.2",
    "archive": "M2.5 4h11v2.5h-11zM3.5 6.5v6h9v-6M6.5 9h3",
    "users": "M6 7.6a2.3 2.3 0 1 0 0-4.6 2.3 2.3 0 0 0 0 4.6zM2.2 13c.3-2.2 1.8-3.4 3.8-3.4s3.5 1.2 3.8 3.4"
             "M10.6 7.4a2 2 0 1 0-.4-3.9M11.4 9.7c1.4.3 2.3 1.4 2.5 3.3",
    "user": "M8 7.6a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2zM3.2 13.6c.4-2.6 2.3-4 4.8-4s4.4 1.4 4.8 4",
    "settings": "M8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM8 2.5v1.4M8 12.1v1.4M2.5 8h1.4M12.1 8h1.4M4.1 4.1l1 1"
                "M10.9 10.9l1 1M4.1 11.9l1-1M10.9 5.1l1-1",
    "more": "M3.8 8h.1M8 8h.1M12.2 8h.1",
    "menu": "M2.5 4.5h11M2.5 8h11M2.5 11.5h11",
    "external": "M6.5 3.5h-3v9h9v-3M9 3.5h3.5V7M7.5 8.5l5-5",
    "lock": "M4.5 7.2h7v6h-7zM5.8 7.2V5.4a2.2 2.2 0 0 1 4.4 0v1.8",
    "link": "M6.8 9.2a2.5 2.5 0 0 0 3.5 0l2-2a2.5 2.5 0 0 0-3.5-3.5l-.7.7M9.2 6.8a2.5 2.5 0 0 0-3.5 0l-2 2"
            "a2.5 2.5 0 0 0 3.5 3.5l.7-.7",
    "clock": "M8 13.5a5.5 5.5 0 1 0 0-11 5.5 5.5 0 0 0 0 11zM8 5v3.2l2 1.3",
    "board": "M2.5 3.5h11v7.5h-11zM8 11v2.5M5.5 13.5h5M5 8.5l2-2 1.5 1.5L11 5.5",
    "pencil": "M10.3 3.2l2.5 2.5-6.6 6.6-3 .5.5-3zM9 4.5l2.5 2.5",
    "trash": "M3 4.5h10M6.3 4.5V3h3.4v1.5M4.4 4.5l.6 8.5h6l.6-8.5M6.8 7v3.8M9.2 7v3.8",
    "copy": "M5.5 5.5h7v7h-7zM3.5 10.5v-7h7",
    "logout": "M6.5 3.5H3.5v9h3M10 5.5L12.5 8 10 10.5M12.5 8H6.5",
    "login": "M9.5 3.5h3v9h-3M6 5.5L8.5 8 6 10.5M8.5 8h-6",
    "share": "M11.5 5.5a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6zM4.5 9.8a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6z"
             "M11.5 14.1a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6zM6.1 7.1l3.8-2.2M6.1 8.9l3.8 2.2",
    "hash": "M6.2 3L5.2 13M10.8 3l-1 10M3 6.2h10M2.6 9.8h10",
    "inbox": "M2.5 9h3l1 1.7h3l1-1.7h3M2.5 9l1.6-5.5h7.8L13.5 9v3.5h-11z",
}


@register.simple_tag
def icon(name, label=None, size=None):
    d = ICON_PATHS.get(name, ICON_PATHS["more"])
    size_attr = format_html(' width="{0}" height="{0}"', size) if size else ''
    if label:
        return format_html(
            '<svg class="ui-icon" viewBox="0 0 16 16"{} fill="none" role="img" aria-label="{}" focusable="false">'
            '<title>{}</title><path d="{}" stroke="currentColor" stroke-width="1.5" '
            'stroke-linecap="round" stroke-linejoin="round"/></svg>',
            size_attr, label, label, d)
    return format_html(
        '<svg class="ui-icon" viewBox="0 0 16 16"{} fill="none" aria-hidden="true" focusable="false">'
        '<path d="{}" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        size_attr, d)


@register.filter
def initials(user):
    """Inicjaly uzytkownika do awatara (imie + nazwisko, inaczej login)."""
    first = (getattr(user, 'first_name', '') or '').strip()
    last = (getattr(user, 'last_name', '') or '').strip()
    if first or last:
        return (first[:1] + last[:1]).upper()
    return (getattr(user, 'username', '') or '?')[:2].upper()


@register.simple_tag
def message_variant(tags):
    """Mapuje tagi komunikatow Django na warianty alertu."""
    tags = tags or ''
    if 'danger' in tags or 'error' in tags:
        return 'danger'
    if 'warning' in tags:
        return 'warning'
    if 'success' in tags:
        return 'success'
    return 'info'


@register.simple_tag
def asset(path):
    """
    Adres pliku statycznego z wersja z zawartosci (``?v=<hash>``), zeby przegladarka
    po zmianie pliku pobrala nowa wersje zamiast uzywac starej z pamieci podrecznej.
    """
    return _asset_url(path)


@lru_cache(maxsize=64)
def _asset_url(path):
    url = static(path)
    found = finders.find(path)
    if not found:
        return url
    with open(found, 'rb') as f:
        version = hashlib.sha256(f.read()).hexdigest()[:10]
    return f'{url}?v={version}'
