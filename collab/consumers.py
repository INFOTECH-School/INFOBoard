import asyncio
import logging
import time
import uuid
from asyncio import gather
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
from typing import List, Optional, Set

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils.timezone import now
from faker import Faker

from draw.utils import (Chain, dump_content, merge_elements, prune_deleted_elements, referenced_file_ids,
                        user_id_for_room)
from draw.utils.auth import ACCESS_EDIT, ACCESS_VIEW, async_room_access_level, user_is_staff
from draw.utils.django_loaded import LoggingAsyncJsonWebsocketConsumer

from . import models as m

logger = logging.getLogger("draw.collab")

create_record = database_sync_to_async(m.ExcalidrawLogRecord.objects.create)
bulk_create_records = database_sync_to_async(m.ExcalidrawLogRecord.objects.bulk_create)
upsert_room = database_sync_to_async(m.ExcalidrawRoom.objects.update_or_create)
get_or_create_room = database_sync_to_async(m.ExcalidrawRoom.objects.get_or_create)


@database_sync_to_async
def get_existing_room(room_name: str) -> Optional[m.ExcalidrawRoom]:
    """Pokoj o podanym ID albo None (takze dla niepoprawnego UUID). Nie tworzy nowych pokoi."""
    try:
        return m.ExcalidrawRoom.objects.get(room_name=uuid.UUID(str(room_name)))
    except (ValueError, m.ExcalidrawRoom.DoesNotExist):
        return None

stored_pseudonym_for_user_in_room = database_sync_to_async(
    m.Pseudonym.stored_pseudonym_for_user_in_room)

@database_sync_to_async
def get_known_file_ids(room_name: str):
    return {
        element_file_id for (element_file_id,)
        in m.ExcalidrawFile.objects
            .filter(belongs_to=room_name)\
            .values_list('element_file_id')}

@database_sync_to_async
def user_name(user):
    return user.username


@database_sync_to_async
def save_room_elements(room_name: str, elements: List[dict]) -> Optional[Set[str]]:
    """
    Scala i zapisuje elementy pokoju (patrz ``CollaborationConsumer.save_room``).

    :returns: ID plikow uzywanych przez zapisane elementy albo None, gdy zapis pominieto
    """
    with transaction.atomic():
        room, created = m.ExcalidrawRoom.objects.select_for_update().get_or_create(room_name=room_name)
        stored = [] if created else room.elements
        stored_versions = {e['id']: e['version'] for e in stored}

        for e in elements:
            if stored_versions.get(e['id'], -1) > e['version']:
                return None

        merged = merge_elements(stored, elements)
        differences = created or len(merged) != len(stored) or any(
            stored_versions.get(e['id'], -1) < e['version'] for e in elements)
        if not differences:
            return None

        merged = prune_deleted_elements(merged, settings.DELETED_ELEMENTS_TTL_MSEC, int(time.time() * 1000))
        room._elements, _ = dump_content(merged, force_compression=True)
        room.save(update_fields=['_elements', 'last_update'])
        return referenced_file_ids(merged)


class CollaborationConsumer(LoggingAsyncJsonWebsocketConsumer):
    allowed_eventtypes = {
        'collaborator_change', 'elements_changed',
        'save_room', 'full_sync', 'files_added'}
    # zdarzenia zmieniajace tablice - niedozwolone dla uzytkownikow "tylko do odczytu"
    write_eventtypes = {'elements_changed', 'save_room', 'full_sync', 'files_added'}
    channel_layer_namespace = 'draw_room_'

    def create_task(self, coro, *, name=None):
        """
        we store the task in a set so it does not get garbage collected. See the important note
        in the docs: https://docs.python.org/3.11/library/asyncio-task.html#asyncio.create_task

        The params are the same as for ``asyncio.create_task()``.

        TODO: add context param in python 3.11
        """
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._tasks: Set[asyncio.Task] = set()

    # region connection handling
    async def connect(self):
        # pylint: disable=attribute-defined-outside-init
        self.kwargs = self.scope['url_route']['kwargs']
        self.user: m.CustomUser = self.scope['user']
        self.room_name = self.kwargs['room_name']
        self.joined = False
        self.read_only = True

        room = await get_existing_room(self.room_name)
        access = await async_room_access_level(self.user, room) if room is not None else None
        if room is not None and access is None and (
                settings.ALLOW_ANONYMOUS_VISITS or self.room_name in settings.PUBLIC_ROOMS):
            access = ACCESS_EDIT

        if access is None:
            logger.warning(
                '%(who)s tried to enter room %(room)s without permission.',
                {'who': (await user_name(self.user)) or 'Someone',
                 'room': self.room_name})
            # klient po otrzymaniu login_required konczy sesje; kod 3000 = brak autoryzacji.
            # samo wywolanie self.disconnect() NIE zamyka gniazda, dlatego close().
            await super().connect()
            await self.send_json({'eventtype': 'login_required'})
            return await self.close(code=3000)

        self.read_only = access == ACCESS_VIEW
        self.tracking_enabled = room.tracking_enabled
        self.room_name = str(room.room_name)

        self.user_room_id = (await stored_pseudonym_for_user_in_room(self.user, room)) \
            if self.user.id is not None \
            else user_id_for_room(uuid.uuid4(), self.room_name)

        await self.channel_layer.group_add(self.group_name, self.channel_name)
        connect = await super().connect()
        self.joined = True

        if self.tracking_enabled:
            # the record can be created some time around here. we don't need to wait for that. but this
            # should only be stored if the connection was successful. it would be nice if this entry
            # would be the first one. however, collabotaror changes may be stored with the created_at
            # datetime being at some point back in time. this happens if the client collected data while
            # the connection has not been established yet. therefore, it just doesn't matter if the room
            # entry record is stored as the first consumer event. it's just a nice data point to have.
            self.create_task(create_record(
                room_name=self.room_name,
                event_type='collaborator_entered',
                user_pseudonym=self.user_room_id,
                _content=b'null',
                _compressed=False))

        return connect

    async def receive_json(self, content, *args, **kwargs):
        """
        Odrzuca wiadomosci od klientow bez dostepu oraz zmiany tablicy od uzytkownikow,
        ktorzy moga ja tylko ogladac.
        """
        if not getattr(self, 'joined', False):
            return None
        if self.read_only and content.get('eventtype') in self.write_eventtypes:
            logger.warning('read-only user tried to send %s to room %s',
                           content.get('eventtype'), self.room_name)
            return None
        return await super().receive_json(content, *args, **kwargs)

    async def disconnect(self, code):
        """
        Notify all collaborators if a client left, so they
        can remove it from their collaborator list, too.
        """
        disconnect = await super().disconnect(code)
        if getattr(self, 'joined', False):
            # it is not mandatory to wait for these. it just needs
            # to be done at some point in the near future.
            self.create_task(self.notify_collaborators_about_leaving())
            if self.tracking_enabled:
                self.create_task(create_record(
                    room_name=self.room_name,
                    event_type='collaborator_left',
                    user_pseudonym=self.user_room_id,
                    _content=b'null',
                    _compressed=False))
        return disconnect

    async def notify_collaborators_about_leaving(self):
        """
        notifiy collaborators about leaving the room and leave the channel layer
        """
        await self.send_event(
            'collaborator_left', collaborator={'userRoomId': self.user_room_id})
        await self.channel_layer.group_discard(self.group_name, self.channel_name)
    # endregion connection handling

    # region user actions
    async def collaborator_change(self, room_name, eventtype, changes: List[dict], **kwargs):
        """
        Forwards all updates to users and their pointers to clients and logs them to the data base.
        """
        # logger.debug("called collaborator_change")
        collaborator_to_send = deepcopy(changes[-1])

        if self.tracking_enabled:
            # the reference datetime is calculated on the server so that we
            # don't have to rely on the client to send the correct datetime.
            # only the time delta of the client actions need to be correct.
            client_reference_dt = collaborator_to_send.get('time', None)
            client_reference_dt = parse_datetime(client_reference_dt) if client_reference_dt else now()
            now_dt = now()

            records = []

            for change in changes:
                del change['username']

                # time recalculation happens here.
                client_dt = change.pop('time', None)
                client_dt = parse_datetime(client_dt) if client_dt else now()
                delta = client_reference_dt - client_dt

                record = m.ExcalidrawLogRecord(
                    room_name=room_name,
                    event_type=eventtype,
                    user_pseudonym=self.user_room_id,
                    created_at=now_dt - delta)
                record.content = change
                records.append(record)

            self.create_task(bulk_create_records(records))

        collaborator_to_send['userRoomId'] = self.user_room_id
        self.create_task(self.send_event(eventtype, changes=[collaborator_to_send]))

    async def full_sync(self, room_name, eventtype, elements, **kwargs):
        """
        Forwards all full syncs to clients, logs them to the data base ~~and saves the room~~.
        """
        await self.elements_changed(room_name, eventtype, elements=elements, **kwargs)

    async def elements_changed(self, room_name, eventtype, elements, **kwargs):
        """
        Forwards all full syncs and single edits to clients and logs them to the data base.
        """
        if self.tracking_enabled:
            record = m.ExcalidrawLogRecord(
                room_name=room_name,
                event_type=eventtype,
                user_pseudonym=self.user_room_id
            )
            record.content = elements
            await gather(
                self.send_event(eventtype, elements=elements, **kwargs),
                database_sync_to_async(record.save)())
        else:
            await self.send_event(eventtype, elements=elements, **kwargs)

    async def files_added(self, room_name, eventtype, fileids: List[str], **kwargs):
        """
        Saves and forwards files that are newly added to the scene.

        This event is not logged to the database as new files can also be detected when a file
        element with a new file ID is added.
        """
        await self.send_event(eventtype, fileids=fileids)

    async def maybe_request_missing_files(self, room_name, file_ids_known_by_client: Set[str]):
        """
        Checks if any files from the request are missing and asks the client to send those.
        """
        known_files = await get_known_file_ids(room_name)
        missing_files = file_ids_known_by_client.difference(known_files)
        if missing_files:
            await self.send_json({
                'eventtype': 'files_missing',
                'missing': list(missing_files)})

    async def save_room(self, room_name, elements, **kwargs):
        """
        Zapisuje stan tablicy przeslany przez klienta.

        - Jesli ktorys przeslany element ma starsza wersje niz zapisana, zapis jest pomijany
          (scalanie wersji robi klient; po scaleniu wysle nowy zapis).
        - Zapisane elementy, ktorych klient nie przeslal, zostaja: klient ich jeszcze nie zna
          (dodal je inny uczestnik albo agent), a Excalidraw nie usuwa elementow inaczej niz
          flaga ``isDeleted``.
        - Dawno zmazane elementy sa wyrzucane (``DELETED_ELEMENTS_TTL_MSEC``).

        Odczyt, scalenie i zapis odbywaja sie w jednej transakcji z blokada wiersza pokoju,
        zeby rownolegle zmiany (np. agenta) nie ginely.
        """
        known_file_ids = await save_room_elements(room_name, elements)
        if known_file_ids is not None:
            await self.maybe_request_missing_files(room_name, known_file_ids)
            logger.debug("room %s saved", room_name)
    # endregion user actions

    # region channel layer handling
    @property
    def group_name(self):
        """ Group name for channel layer communication """
        return self.channel_layer_namespace + self.room_name

    async def send_event(self, eventtype, **event_args):
        """
        Helper to forward messages to other clients using channel layers.
        """
        await self.channel_layer.group_send(self.group_name, {
            'type': 'notify_client',
            'notification': {
                'eventtype': eventtype,
                **event_args
            },
            'sender': self.channel_name
        })

    async def notify_client(self, event: dict):
        """
        Receives broadcast commissions for notifying clients.
        """
        # dont't send the event back to the sender
        if event['sender'] != self.channel_name:
            await self.send_json(event['notification'])
    # endregion channel layer handling


REPLAY_BATCH_SIZE = 100


@database_sync_to_async
def get_log_records(ids):
    """Pobiera wiele wpisow logu jednym zapytaniem (slownik id -> wpis)."""
    return m.ExcalidrawLogRecord.objects.in_bulk(ids)

@database_sync_to_async
def get_log_record_info_for_room(room_name):
    return list(m.ExcalidrawLogRecord.objects
        .filter(room_name=room_name)
        .order_by('created_at')
        .values_list('id', 'created_at'))

MAX_WAIT_TIME = timedelta(milliseconds=settings.BROADCAST_RESOLUTION_THROTTLE_MSEC)


class ReplayConsumer(AsyncJsonWebsocketConsumer):
    allowed_eventtypes = {'start_replay', 'pause_replay', 'restart_replay'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._tasks: set[asyncio.Task] = set()

    def create_task(self, coro, *, name=None):
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def connect(self):
        # Pobierz użytkownika i sprawdź uprawnienia
        self.user: m.CustomUser = self.scope.get('user')
        if not await user_is_staff(self.user):
            logger.debug("User %s is not staff", self.user)
            return await self.close()

        logger.debug("User %s is staff", self.user)
        url_route: dict = self.scope.get('url_route', {})
        room_name_value = url_route.get('kwargs', {}).get('room_name')

        try:
            # Konwertujemy room_name na UUID – jeśli się nie uda, wychodzimy
            self.room_name = uuid.UUID(room_name_value)
        except (ValueError, TypeError):
            logger.error("Invalid room_name UUID: %s", room_name_value)
            return await self.close()

        # Inicjalizacja pseudonimów użytkowników
        faker = Faker()
        self.encountered_user_pseudonyms = defaultdict(faker.name)

        # Upewniamy się, że task nie zostanie przerwany w trakcie wysyłania wiadomości
        self.message_was_sent_condition = asyncio.Condition()

        await super().connect()
        # Połączenie zostało nawiązane – wysyłamy reset przycisku sterowania
        await self.send_json({'eventtype': 'pause_replay'})

    async def receive_json(self, content, *args, **kwargs):
        """
        Loguje nieznane wiadomości bez rzucania wyjątku.
        """
        try:
            await super().receive_json(content, *args, **kwargs)
        except ValueError as e:
            logger.debug("ValueError in receive_json: %s", e)

    async def disconnect(self, code):
        if await self.cancel_replay_task():
            logger.debug('Client disconnected before replay of room %s finished.', self.room_name)
        return await super().disconnect(code)

    async def cancel_replay_task(self) -> bool:
        """
        Przerywa zadanie replay, jeśli jest aktywne.
        :returns: True, jeśli zadanie zostało anulowane.
        """
        if hasattr(self, 'replay_task') and hasattr(self, 'message_was_sent_condition'):
            async with self.message_was_sent_condition:
                self.replay_task.cancel()
            return True
        return False

    async def init_replay(self):
        """
        Inicjalizuje replay, obliczając całkowity czas trwania na podstawie logów.
        """
        self.log_record_info = await get_log_record_info_for_room(room_name=self.room_name)
        # Wpisy logu pobieramy partiami zamiast jednym zapytaniem na kazde zdarzenie.
        self.log_record_cache = {}

        prev_record_time = self.log_record_info[0][1]
        delta = timedelta(0)
        for _, curr_record_time in self.log_record_info[1:]:
            delta += min(MAX_WAIT_TIME, curr_record_time - prev_record_time)
            prev_record_time = curr_record_time
        duration = int(delta.total_seconds() * 1000)

        logger.debug("Replay initialized. Duration: %d ms", duration)

        await self.send_json({
            'eventtype': 'reset_scene',
            'duration': duration,
        })

    async def start_replay(self, *args, **kwargs):
        logger.info('Start replay mode for room %s', self.room_name)
        if not getattr(self, 'log_record_info', []):
            await self.init_replay()
        self.replay_task = self.create_task(self.send_then_wait())
        await self.send_json({'eventtype': 'start_replay'})

    async def pause_replay(self, *args, **kwargs):
        if await self.cancel_replay_task():
            logger.debug('Replay for room %s paused.', self.room_name)
            await self.send_json({'eventtype': 'pause_replay'})

    async def restart_replay(self, *args, **kwargs):
        logger.debug('Restart replay of room %s', self.room_name)
        await self.cancel_replay_task()
        await self.init_replay()
        await self.start_replay()

    async def send_next_event(self):
        log_id, _ = self.log_record_info.pop(0)
        record = await self.get_cached_log_record(log_id)
        if record is None:
            return
        if record.event_type in ['full_sync', 'elements_changed']:
            await self.send_json({
                'eventtype': record.event_type,
                'elements': record.content,
            })
        elif record.event_type == 'collaborator_change':
            await self.send_json({
                'eventtype': 'collaborator_change',
                'changes': [{
                    **record.content,
                    'username': self.encountered_user_pseudonyms[record.user_pseudonym],
                    'userRoomId': record.user_pseudonym,
                }]
            })

    async def get_cached_log_record(self, log_id) -> Optional[m.ExcalidrawLogRecord]:
        cache = getattr(self, 'log_record_cache', None)
        if cache is None:
            cache = self.log_record_cache = {}
        if log_id not in cache:
            # log_id zostal juz zdjety z kolejki, wiec dokladamy go do partii recznie.
            batch = [log_id] + [i for i, _ in self.log_record_info[:REPLAY_BATCH_SIZE - 1]]
            cache.clear()
            cache.update(await get_log_records(batch))
        return cache.pop(log_id, None)

    async def send_then_wait(self):
        if self.log_record_info:
            # Jeśli mamy co najmniej dwa wpisy, obliczamy czas oczekiwania
            if len(self.log_record_info) >= 2:
                current_timestamp = self.log_record_info[0][1]
                next_timestamp = self.log_record_info[1][1]
                sleep_delta = next_timestamp - current_timestamp
                sleep_time = min(MAX_WAIT_TIME, sleep_delta)
            else:
                sleep_time = timedelta(0)

            async with self.message_was_sent_condition:
                await self.send_next_event()
            await asyncio.sleep(sleep_time.total_seconds())
            self.replay_task = self.create_task(self.send_then_wait())
        else:
            async with self.message_was_sent_condition:
                await self.send_json({'eventtype': 'pause_replay'})
