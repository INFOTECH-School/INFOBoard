"""
Render tablicy do PNG, zeby agent mogl odczytac pismo odreczne (``freedraw``) i rysunki,
ktorych tresci nie da sie opisac samymi wspolrzednymi z ``simplify``.

Uproszczony odpowiednik rysowania Excalidraw: bez stylu "szkicowego", wypelnien kreskowanych
i obrazkow (w miejscu obrazka jest ramka z podpisem). Kolejnosc rysowania = kolejnosc elementow.
"""
import functools
import io
import math
from typing import List, Optional, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageFont

MAX_SIDE = 1600      # dluzszy bok obrazu w px
MAX_UPSCALE = 2.0    # male tablice powiekszamy, zeby pismo bylo czytelne
MARGIN = 40          # margines w jednostkach tablicy
DEFAULT_COLOR = '#1e1e1e'
DEFAULT_FONT_SIZE = 20
LINEAR = ('freedraw', 'line', 'arrow')
SHAPES = ('rectangle', 'ellipse', 'diamond', 'image', 'frame')
# czcionki z polskimi znakami (Dockerfile instaluje fonts-dejavu-core); domyslna z Pillow ich nie ma
FONT_PATHS = (
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    '/System/Library/Fonts/Supplemental/Arial Unicode.ttf',
)

Point = Tuple[float, float]


class EmptyBoard(ValueError):
    pass


def _color(value: Optional[str], default: Optional[str]) -> Optional[str]:
    if not value or value == 'transparent':
        return default
    try:
        ImageColor.getrgb(value)
    except ValueError:
        return default
    return value


@functools.lru_cache(maxsize=64)
def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_PATHS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _rotate(points: List[Point], element: dict) -> List[Point]:
    angle = element.get('angle') or 0
    if not angle:
        return points
    cx = element.get('x', 0) + element.get('width', 0) / 2
    cy = element.get('y', 0) + element.get('height', 0) / 2
    cos, sin = math.cos(angle), math.sin(angle)
    return [(cx + (px - cx) * cos - (py - cy) * sin, cy + (px - cx) * sin + (py - cy) * cos)
            for px, py in points]


def _outline(element: dict) -> List[Point]:
    """Punkty elementu w ukladzie tablicy (linie: kolejne punkty, ksztalty: wielokat obrysu)."""
    x, y = element.get('x', 0), element.get('y', 0)
    w, h = element.get('width', 0), element.get('height', 0)
    kind = element.get('type')
    if kind in LINEAR:
        points = [(x + p[0], y + p[1]) for p in element.get('points') or []
                  if isinstance(p, (list, tuple)) and len(p) >= 2]
    elif kind == 'ellipse':
        points = [(x + w / 2 + w / 2 * math.cos(t), y + h / 2 + h / 2 * math.sin(t))
                  for t in (i * math.pi / 32 for i in range(64))]
    elif kind == 'diamond':
        points = [(x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h), (x, y + h / 2)]
    else:  # rectangle, image, frame, text
        points = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    return _rotate(points, element)


def _arrowhead(draw: ImageDraw.ImageDraw, points: List[Point], color: str, width: int):
    (x1, y1), (x2, y2) = points[-2], points[-1]
    length = math.hypot(x2 - x1, y2 - y1)
    if length == 0:
        return
    size = max(8, width * 4)
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    for side in (1, -1):
        bx = x2 - size * (ux * math.cos(0.45) - side * uy * math.sin(0.45))
        by = y2 - size * (uy * math.cos(0.45) + side * ux * math.sin(0.45))
        draw.line([(x2, y2), (bx, by)], fill=color, width=width)


def render_png(elements: List[dict]) -> bytes:
    """PNG z niezmazanych elementow tablicy. Pusta tablica -> ``EmptyBoard``."""
    live = [e for e in elements if not e.get('isDeleted') and e.get('type')]
    outlines = [(e, _outline(e)) for e in live]
    all_points = [p for _, pts in outlines for p in pts]
    if not all_points:
        raise EmptyBoard('Tablica jest pusta.')

    min_x = min(p[0] for p in all_points) - MARGIN
    min_y = min(p[1] for p in all_points) - MARGIN
    span_x = max(p[0] for p in all_points) + MARGIN - min_x
    span_y = max(p[1] for p in all_points) + MARGIN - min_y
    scale = min(MAX_UPSCALE, MAX_SIDE / max(span_x, span_y))
    image = Image.new('RGB', (max(1, round(span_x * scale)), max(1, round(span_y * scale))), 'white')
    draw = ImageDraw.Draw(image)

    def to_px(points: List[Point]) -> List[Point]:
        return [((px - min_x) * scale, (py - min_y) * scale) for px, py in points]

    for element, points in outlines:
        kind = element['type']
        color = _color(element.get('strokeColor'), DEFAULT_COLOR)
        stroke = element.get('strokeWidth') or 1
        px = to_px(points)
        if kind == 'text':
            size = max(6, round((element.get('fontSize') or DEFAULT_FONT_SIZE) * scale))
            draw.multiline_text(px[0], str(element.get('text') or ''), fill=color,
                                font=_font(size))
        elif kind in LINEAR:
            # freedraw w Excalidraw jest wyraznie grubszy niz strokeWidth
            width = max(2, round(stroke * (2.5 if kind == 'freedraw' else 1.5) * scale))
            span = max((max(c[i] for c in px) - min(c[i] for c in px) for i in (0, 1)), default=0)
            if px and span < width:  # kropka (nad "i", znak mnozenia): krotsza niz grubosc pisaka
                cx = sum(c[0] for c in px) / len(px)
                cy = sum(c[1] for c in px) / len(px)
                r = max(width * 0.75, 3)
                draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
            elif px:
                draw.line(px, fill=color, width=width, joint='curve')
                if kind == 'arrow' and element.get('endArrowhead'):
                    _arrowhead(draw, px, color, width)
                if kind == 'arrow' and element.get('startArrowhead'):
                    _arrowhead(draw, px[::-1], color, width)
        elif kind in SHAPES:
            width = max(1, round(stroke * 1.5 * scale))
            fill = _color(element.get('backgroundColor'), None)
            if kind == 'image':
                color, fill = '#868e96', '#f1f3f5'
            draw.polygon(px, outline=color, fill=fill, width=width)
            label = {'image': '[obrazek]', 'frame': element.get('name') or ''}.get(kind)
            if label:
                draw.text((px[0][0] + 4, px[0][1] + 4), label, fill=color,
                          font=_font(max(10, round(14 * scale))))

    buffer = io.BytesIO()
    image.save(buffer, 'PNG', optimize=True)
    return buffer.getvalue()
