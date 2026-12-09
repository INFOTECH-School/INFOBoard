"""
Budowanie elementow Excalidraw z prostych opisow agenta i odczyt tablicy w uproszczonej postaci.

Pola elementow wg typow @excalidraw/excalidraw 0.17.6 (types/element/types.d.ts):
- wspolne: id, type, x, y, width, height, angle, strokeColor, backgroundColor, fillStyle,
  strokeWidth, strokeStyle, roundness ({type, value?} | null), roughness, opacity, seed, version,
  versionNonce, isDeleted, groupIds, frameId, boundElements ([{id, type}] | null), updated, link, locked
- text: fontSize, fontFamily (Virgil=1, Helvetica=2, Cascadia=3, Assistant=4), text, baseline,
  textAlign (left|center|right), verticalAlign (top|middle|bottom), containerId, originalText, lineHeight
- line/arrow: points ([[x, y], ...] wzgledem x/y), lastCommittedPoint, startBinding/endBinding
  ({elementId, focus, gap} | null), startArrowhead/endArrowhead (arrow|bar|dot|triangle | null)
- roundness: LEGACY=1, PROPORTIONAL_RADIUS=2, ADAPTIVE_RADIUS=3

Elementy wysylane na zywo (``updateScene``) nie przechodza przez ``restoreElements`` Excalidraw,
wiec musza miec wszystkie pola.
"""
import math
import random
import re
import secrets
import time
from typing import Dict, List, Optional, Tuple

MAX_ELEMENTS_PER_CALL = 200
MAX_READ_ELEMENTS = 2000
SHAPE_TYPES = ('rectangle', 'ellipse', 'diamond')
LINEAR_TYPES = ('arrow', 'line')
ALLOWED_TYPES = SHAPE_TYPES + LINEAR_TYPES + ('text',)
COORD_LIMIT = 1_000_000
MAX_TEXT = 2000
COLOR_RE = re.compile(r'^(#[0-9a-fA-F]{3,8}|transparent)$')
FONT_FAMILIES = {'odręczny': 1, 'reczny': 1, 'hand': 1, 'normalny': 2, 'normal': 2, 'kod': 3, 'code': 3}
LINE_HEIGHT = 1.25
BOUND_TEXT_PADDING = 5


class ElementError(ValueError):
    """Bledny opis elementu. ``index`` wskazuje element w przeslanej liscie."""

    def __init__(self, index: int, message: str):
        super().__init__(f'Element #{index}: {message}')
        self.index = index


def _new_id() -> str:
    return secrets.token_urlsafe(15)[:20]


def _now_ms() -> int:
    return int(time.time() * 1000)


def _base(element_type: str, x: float, y: float, width: float, height: float, opts: dict) -> dict:
    return {
        'id': _new_id(),
        'type': element_type,
        'x': x, 'y': y, 'width': width, 'height': height, 'angle': 0,
        'strokeColor': opts.get('strokeColor') or '#1e1e1e',
        'backgroundColor': opts.get('backgroundColor') or 'transparent',
        'fillStyle': 'solid',
        'strokeWidth': 2,
        'strokeStyle': opts.get('strokeStyle') or 'solid',
        'roundness': None,
        'roughness': 1,
        'opacity': 100,
        'seed': random.randint(1, 2 ** 31 - 1),
        'version': 1,
        'versionNonce': random.randint(1, 2 ** 31 - 1),
        'isDeleted': False,
        'groupIds': [],
        'frameId': None,
        'boundElements': None,
        'updated': _now_ms(),
        'link': None,
        'locked': False,
    }


def _measure(text: str, font_size: float) -> Tuple[float, float]:
    """Przyblizony rozmiar tekstu (Excalidraw przeliczy go przy edycji)."""
    lines = text.split('\n') or ['']
    width = max(len(line) for line in lines) * font_size * 0.6
    height = len(lines) * font_size * LINE_HEIGHT
    return max(width, font_size * 0.6), height


def _text(text: str, x: float, y: float, opts: dict, container: Optional[dict] = None) -> dict:
    font_size = float(opts.get('fontSize') or 20)
    width, height = _measure(text, font_size)
    align = opts.get('textAlign') or ('center' if container else 'left')
    element = _base('text', x, y, width, height, opts)
    element.update({
        'strokeColor': opts.get('textColor') or opts.get('strokeColor') or '#1e1e1e',
        'backgroundColor': 'transparent',
        'fontSize': font_size,
        'fontFamily': FONT_FAMILIES.get(str(opts.get('font') or '').lower(), 1),
        'text': text,
        'originalText': text,
        'baseline': round(font_size * 0.9),
        'textAlign': align,
        'verticalAlign': 'middle' if container else 'top',
        'containerId': container['id'] if container else None,
        'lineHeight': LINE_HEIGHT,
    })
    if container:
        # wysrodkowanie w kontenerze
        element['x'] = container['x'] + (container['width'] - width) / 2
        element['y'] = container['y'] + (container['height'] - height) / 2
    return element


def _number(spec: dict, key: str, index: int, default: Optional[float] = None, minimum: Optional[float] = None) -> float:
    value = spec.get(key, default)
    if value is None:
        raise ElementError(index, f'brak pola "{key}"')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ElementError(index, f'pole "{key}" musi byc liczba')
    if abs(value) > COORD_LIMIT:
        raise ElementError(index, f'pole "{key}" jest poza zakresem')
    if minimum is not None and value < minimum:
        raise ElementError(index, f'pole "{key}" musi byc >= {minimum}')
    return float(value)


def _validate_common(spec: dict, index: int):
    for key in ('strokeColor', 'backgroundColor', 'textColor'):
        if key in spec and spec[key] is not None and not COLOR_RE.match(str(spec[key])):
            raise ElementError(index, f'pole "{key}" musi byc kolorem #rrggbb albo "transparent"')
    if 'strokeStyle' in spec and spec['strokeStyle'] not in (None, 'solid', 'dashed', 'dotted'):
        raise ElementError(index, 'strokeStyle: solid, dashed albo dotted')
    if 'textAlign' in spec and spec['textAlign'] not in (None, 'left', 'center', 'right'):
        raise ElementError(index, 'textAlign: left, center albo right')
    text = spec.get('text')
    if text is not None and (not isinstance(text, str) or len(text) > MAX_TEXT):
        raise ElementError(index, f'tekst musi byc napisem do {MAX_TEXT} znakow')
    if 'fontSize' in spec:
        _number(spec, 'fontSize', index, minimum=4)


def _bind(arrow: dict, target: dict, side: str):
    arrow[f'{side}Binding'] = {'elementId': target['id'], 'focus': 0, 'gap': 8}
    target['boundElements'] = (target['boundElements'] or []) + [{'id': arrow['id'], 'type': 'arrow'}]


def _center(element: dict) -> Tuple[float, float]:
    return element['x'] + element['width'] / 2, element['y'] + element['height'] / 2


def build_elements(specs: list, existing: List[dict]) -> List[dict]:
    """
    Buduje pelne elementy Excalidraw z opisow agenta.

    Opis: ``{"type": "rectangle|ellipse|diamond|text|arrow|line", "x", "y", ...}``
    - ksztalty: ``width``, ``height``, opcjonalnie ``text`` (podpis w srodku)
    - tekst: ``text``, opcjonalnie ``fontSize``, ``font`` (odręczny|normalny|kod), ``textAlign``
    - strzalka/linia: ``points`` ([[x, y], ...] w ukladzie tablicy) albo ``from``/``to`` jako
      ID elementow (istniejacych albo ``ref`` elementu z tej samej listy)
    - opcjonalnie: ``ref`` (nazwa do uzycia w ``from``/``to``), ``strokeColor``,
      ``backgroundColor``, ``strokeStyle``

    Kolejnosc wyniku: elementy w kolejnosci opisow, tekst w ksztalcie zaraz za ksztaltem.

    :raises ElementError: przy pierwszym blednym opisie (nic nie jest tworzone)
    """
    if not isinstance(specs, list) or not specs:
        raise ElementError(0, 'podaj niepusta liste elementow')
    if len(specs) > MAX_ELEMENTS_PER_CALL:
        raise ElementError(MAX_ELEMENTS_PER_CALL, f'najwyzej {MAX_ELEMENTS_PER_CALL} elementow w jednym wywolaniu')

    existing_by_id = {e['id']: e for e in existing if not e.get('isDeleted')}
    refs: Dict[str, dict] = {}
    result: List[dict] = []
    touched_existing: Dict[str, dict] = {}
    pending_links = []

    for index, spec in enumerate(specs):
        if not isinstance(spec, dict):
            raise ElementError(index, 'opis elementu musi byc obiektem')
        element_type = spec.get('type')
        if element_type not in ALLOWED_TYPES:
            raise ElementError(index, f'nieznany typ "{element_type}"; dozwolone: {", ".join(ALLOWED_TYPES)}')
        _validate_common(spec, index)

        if element_type in SHAPE_TYPES:
            x, y = _number(spec, 'x', index), _number(spec, 'y', index)
            width = _number(spec, 'width', index, minimum=1)
            height = _number(spec, 'height', index, minimum=1)
            shape = _base(element_type, x, y, width, height, spec)
            if element_type == 'rectangle':
                shape['roundness'] = {'type': 3}
            elif element_type == 'diamond':
                shape['roundness'] = {'type': 2}
            result.append(shape)
            if spec.get('text'):
                label = _text(spec['text'], x, y, spec, container=shape)
                shape['boundElements'] = [{'id': label['id'], 'type': 'text'}]
                result.append(label)
            created = shape
        elif element_type == 'text':
            if not spec.get('text'):
                raise ElementError(index, 'element tekstowy wymaga pola "text"')
            created = _text(spec['text'], _number(spec, 'x', index), _number(spec, 'y', index), spec)
            result.append(created)
        else:
            created = _base(element_type, 0, 0, 0, 0, spec)
            created.update({
                'roundness': {'type': 2} if element_type == 'arrow' else None,
                'points': [], 'lastCommittedPoint': None,
                'startBinding': None, 'endBinding': None,
                'startArrowhead': None,
                'endArrowhead': 'arrow' if element_type == 'arrow' else None,
            })
            if spec.get('points') is not None:
                points = spec['points']
                if not isinstance(points, list) or len(points) < 2 or len(points) > 500:
                    raise ElementError(index, '"points" to lista od 2 do 500 punktow [x, y]')
                absolute = []
                for point in points:
                    if (not isinstance(point, (list, tuple)) or len(point) != 2
                            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                                   or abs(v) > COORD_LIMIT for v in point)):
                        raise ElementError(index, 'kazdy punkt to [x, y] z liczbami')
                    absolute.append((float(point[0]), float(point[1])))
                _set_points(created, absolute)
            elif spec.get('from') and spec.get('to'):
                pending_links.append((index, created, spec['from'], spec['to']))
            else:
                raise ElementError(index, f'{element_type} wymaga "points" albo "from" i "to"')
            result.append(created)

        ref = spec.get('ref')
        if ref is not None:
            if not isinstance(ref, str) or not ref or ref in refs:
                raise ElementError(index, '"ref" musi byc unikalnym napisem')
            refs[ref] = created

    for index, arrow, start_key, end_key in pending_links:
        start = refs.get(start_key) or existing_by_id.get(start_key)
        end = refs.get(end_key) or existing_by_id.get(end_key)
        if start is None or end is None:
            raise ElementError(index, f'nie znaleziono elementu "{start_key if start is None else end_key}"')
        for target in (start, end):
            if target['id'] in existing_by_id and target['id'] not in touched_existing:
                touched_existing[target['id']] = dict(target)
        start = touched_existing.get(start['id'], start)
        end = touched_existing.get(end['id'], end)
        _set_points(arrow, [_edge_point(start, _center(end)), _edge_point(end, _center(start))])
        if arrow['type'] == 'arrow':
            _bind(arrow, start, 'start')
            _bind(arrow, end, 'end')

    for element in touched_existing.values():
        element['version'] = element.get('version', 1) + 1
        element['versionNonce'] = random.randint(1, 2 ** 31 - 1)
        element['updated'] = _now_ms()
    return result + list(touched_existing.values())


def _edge_point(element: dict, toward: Tuple[float, float]) -> Tuple[float, float]:
    """Punkt na brzegu prostokata otaczajacego element, w strone ``toward``."""
    cx, cy = _center(element)
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    half_w, half_h = element['width'] / 2 + 8, element['height'] / 2 + 8
    scale = min(half_w / abs(dx) if dx else math.inf, half_h / abs(dy) if dy else math.inf)
    return cx + dx * scale, cy + dy * scale


def _set_points(element: dict, absolute: List[Tuple[float, float]]):
    ox, oy = absolute[0]
    points = [[px - ox, py - oy] for px, py in absolute]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    element.update({'x': ox, 'y': oy, 'points': points,
                    'width': max(xs) - min(xs), 'height': max(ys) - min(ys)})


def mark_deleted(elements: List[dict], ids: List[str]) -> Tuple[List[dict], List[str]]:
    """
    Oznacza elementy jako usuniete (jak gumka w Excalidraw), razem z ich podpisami.

    :returns: (zmienione elementy, ID ktorych nie znaleziono)
    """
    by_id = {e['id']: e for e in elements if not e.get('isDeleted')}
    wanted = list(dict.fromkeys(ids))
    missing = [i for i in wanted if i not in by_id]
    to_delete = set(i for i in wanted if i in by_id)
    for element_id in list(to_delete):
        for bound in by_id[element_id].get('boundElements') or []:
            if bound.get('type') == 'text' and bound.get('id') in by_id:
                to_delete.add(bound['id'])
    changed = []
    for element_id in to_delete:
        element = dict(by_id[element_id])
        element.update({'isDeleted': True, 'version': element.get('version', 1) + 1,
                        'versionNonce': random.randint(1, 2 ** 31 - 1), 'updated': _now_ms()})
        changed.append(element)
    return changed, missing


def simplify(elements: List[dict], limit: int = MAX_READ_ELEMENTS) -> Tuple[List[dict], bool]:
    """
    Uproszczona, czytelna dla agenta postac niezmazanych elementow tablicy.
    Podpisy ksztaltow sa doklejane do ksztaltu jako ``text``.

    :returns: (elementy, czy lista zostala obcieta)
    """
    live = [e for e in elements if not e.get('isDeleted')]
    labels = {e['containerId']: e.get('text', '') for e in live if e.get('type') == 'text' and e.get('containerId')}
    result = []
    for e in live:
        if e.get('type') == 'text' and e.get('containerId'):
            continue
        item = {
            'id': e['id'], 'type': e.get('type'),
            'x': round(e.get('x', 0), 1), 'y': round(e.get('y', 0), 1),
            'width': round(e.get('width', 0), 1), 'height': round(e.get('height', 0), 1),
        }
        text = e.get('text') if e.get('type') == 'text' else labels.get(e['id'])
        if text:
            item['text'] = text
        if e.get('strokeColor') and e.get('strokeColor') != '#1e1e1e':
            item['strokeColor'] = e['strokeColor']
        if e.get('backgroundColor') and e.get('backgroundColor') != 'transparent':
            item['backgroundColor'] = e['backgroundColor']
        if e.get('type') in LINEAR_TYPES:
            if e.get('startBinding'):
                item['from'] = e['startBinding'].get('elementId')
            if e.get('endBinding'):
                item['to'] = e['endBinding'].get('elementId')
        result.append(item)
    return result[:limit], len(result) > limit
