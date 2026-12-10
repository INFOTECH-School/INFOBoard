"""
Zapis zmian agenta na tablicy: transakcja z blokada pokoju, rozeslanie do otwartych tablic
przez channel layer i wpis w historii (jesli sledzenie jest wlaczone).
"""
import logging
import time
from typing import Callable, List, Tuple

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db import transaction

from collab.consumers import CollaborationConsumer
from collab.models import ExcalidrawLogRecord, ExcalidrawRoom, Pseudonym
from draw.utils import dump_content, prune_deleted_elements

logger = logging.getLogger('draw.agents')


def apply_room_change(room: ExcalidrawRoom, user, token_prefix: str,
                      change: Callable[[List[dict]], Tuple[List[dict], object]]):
    """
    Wykonuje ``change(elementy) -> (zmienione_elementy, wynik)`` na aktualnym stanie pokoju.

    Zmienione elementy z istniejacym ID zastepuja stare (w tym samym miejscu osi Z),
    nowe sa dopisywane na koncu. Zwraca ``wynik`` funkcji ``change``.
    """
    with transaction.atomic():
        locked = ExcalidrawRoom.objects.select_for_update().get(pk=room.pk)
        elements = locked.elements
        changed, result = change(elements)
        if not changed:
            return result

        changed_by_id = {e['id']: e for e in changed}
        merged = [changed_by_id.pop(e['id'], e) for e in elements]
        merged.extend(e for e in changed if e['id'] in changed_by_id)
        merged = prune_deleted_elements(merged, settings.DELETED_ELEMENTS_TTL_MSEC,
                                        int(time.time() * 1000))
        locked._elements, _ = dump_content(merged, force_compression=True)
        locked.save(update_fields=['_elements', 'last_update'])

        # kolejnosc dla rekoncyliacji po stronie przegladarki (pole "parent" = poprzednik)
        index = {e['id']: i for i, e in enumerate(merged)}
        broadcast = []
        for element in changed:
            i = index.get(element['id'])
            if i is None:
                continue
            broadcast.append({**element, 'parent': '^' if i == 0 else merged[i - 1]['id']})

        if locked.tracking_enabled:
            record = ExcalidrawLogRecord(room_name=locked.room_name, event_type='elements_changed',
                                         user_pseudonym=Pseudonym.stored_pseudonym_for_user_in_room(user, locked))
            record.content = changed
            record.save()

        room_name = str(locked.room_name)
        transaction.on_commit(lambda: _broadcast(room_name, broadcast, token_prefix))
    return result


def _broadcast(room_name: str, elements: List[dict], token_prefix: str):
    layer = get_channel_layer()
    if layer is None or not elements:
        return
    try:
        async_to_sync(layer.group_send)(CollaborationConsumer.channel_layer_namespace + room_name, {
            'type': 'notify_client',
            'notification': {'eventtype': 'elements_changed', 'elements': elements},
            'sender': f'agent:{token_prefix}',
        })
    except Exception:  # zapis juz jest w bazie; otwarte tablice zobacza zmiane po odswiezeniu
        logger.exception('nie udalo sie rozeslac zmian agenta do pokoju %s', room_name)
