from draw import settings


def version(request):
    return {'VERSION': settings.SOFT_VERSION}

def year(request):
    return {'YEAR': settings.NOW_YEAR}


THEMES = ('light', 'dark')
ACCENTS = ('blue', 'violet', 'teal', 'rose', 'green')


def appearance(request):
    """Motyw i kolor przewodni z ciasteczek ustawianych w ustawieniach konta."""
    theme = request.COOKIES.get('ib_theme')
    accent = request.COOKIES.get('ib_accent')
    return {
        'UI_THEME': theme if theme in THEMES else 'light',
        'UI_ACCENT': accent if accent in ACCENTS else 'blue',
    }
