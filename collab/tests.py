from django.test import SimpleTestCase

from collab.models import ExcalidrawRoom
from draw.utils import load_content, prune_deleted_elements, referenced_file_ids

DAY = 24 * 60 * 60 * 1000
NOW = 1_800_000_000_000


def el(id, deleted=False, updated=NOW, **extra):
    return {'id': id, 'isDeleted': deleted, 'updated': updated, 'version': 1, **extra}


class PruneDeletedElementsTests(SimpleTestCase):
    def test_keeps_live_elements_regardless_of_age(self):
        elements = [el('a', updated=NOW - 10 * DAY), el('b')]
        self.assertEqual(prune_deleted_elements(elements, DAY, NOW), elements)

    def test_removes_old_deleted_elements(self):
        elements = [el('a'), el('old', deleted=True, updated=NOW - 2 * DAY)]
        self.assertEqual([e['id'] for e in prune_deleted_elements(elements, DAY, NOW)], ['a'])

    def test_keeps_recently_deleted_elements_as_tombstones(self):
        elements = [el('fresh', deleted=True, updated=NOW - 60_000)]
        self.assertEqual(prune_deleted_elements(elements, DAY, NOW), elements)

    def test_deleted_element_without_timestamp_is_treated_as_old(self):
        elements = [{'id': 'x', 'isDeleted': True}]
        self.assertEqual(prune_deleted_elements(elements, DAY, NOW), [])

    def test_keeps_order(self):
        elements = [el('1'), el('2', deleted=True, updated=0), el('3'), el('4')]
        self.assertEqual([e['id'] for e in prune_deleted_elements(elements, DAY, NOW)], ['1', '3', '4'])


class ReferencedFileIdsTests(SimpleTestCase):
    def test_only_files_of_live_elements(self):
        elements = [
            el('img1', type='image', fileId='f1'),
            el('img2', deleted=True, type='image', fileId='f2'),
            el('line'),
            el('img3', type='image', fileId=None),
        ]
        self.assertEqual(referenced_file_ids(elements), {'f1'})


class RoomElementsSetterTests(SimpleTestCase):
    def test_setter_stores_compressed_bytes(self):
        room = ExcalidrawRoom()
        room.elements = [el('a')]
        self.assertIsInstance(room._elements, bytes)
        self.assertEqual(load_content(room._elements, compressed=True), [el('a')])


# region bezpieczenstwo dostepu
import base64 as _b64  # noqa: E402

from asgiref.sync import sync_to_async  # noqa: E402
from channels.routing import URLRouter  # noqa: E402
from channels.testing import WebsocketCommunicator  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.test import TestCase, TransactionTestCase, override_settings  # noqa: E402
from django.urls import reverse  # noqa: E402

from collab import urls_ws  # noqa: E402
from collab.models import BoardGroups, CustomUser, ExcalidrawLogRecord, parse_base64_data_url  # noqa: E402
from draw.utils.auth import ACCESS_EDIT, ACCESS_VIEW, room_access_level  # noqa: E402

PNG_1PX = _b64.b64encode(
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
).decode()


def make_users_and_room():
    owner = CustomUser.objects.create_user('owner', password='x', is_creator=True)
    member = CustomUser.objects.create_user('member', password='x')
    drawer = CustomUser.objects.create_user('drawer', password='x')
    stranger = CustomUser.objects.create_user('stranger', password='x', is_creator=True)
    room = ExcalidrawRoom.objects.create(user_room_name='lekcja', room_created_by=owner)
    room.elements = [el('a')]
    room.save()
    group = BoardGroups.objects.create(class_name='1A', owner=owner)
    group.boards.add(room)
    group.users.add(member, drawer)
    room.users_that_can_draw.add(drawer)
    return owner, member, drawer, stranger, room


class DataUrlTests(SimpleTestCase):
    def test_accepts_base64_data_url(self):
        mime, data = parse_base64_data_url(f'data:image/png;base64,{PNG_1PX}')
        self.assertEqual(mime, 'image/png')
        self.assertTrue(data.startswith(b'\x89PNG'))

    def test_rejects_remote_and_local_urls(self):
        for url in ('http://169.254.169.254/latest/x.png', 'file:///etc/passwd.png',
                    'https://example.com/a.png', 'data:image/png,notbase64', ''):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                parse_base64_data_url(url)


class RoomAccessLevelTests(TestCase):
    def test_levels(self):
        owner, member, drawer, stranger, room = make_users_and_room()
        staff = CustomUser.objects.create_user('staff', password='x', is_staff=True)
        from django.contrib.auth.models import AnonymousUser
        self.assertEqual(room_access_level(owner, room), ACCESS_EDIT)
        self.assertEqual(room_access_level(staff, room), ACCESS_EDIT)
        self.assertEqual(room_access_level(drawer, room), ACCESS_EDIT)
        self.assertEqual(room_access_level(member, room), ACCESS_VIEW)
        self.assertIsNone(room_access_level(stranger, room))
        self.assertIsNone(room_access_level(AnonymousUser(), room))


class BoardPermissionsViewTests(TestCase):
    def test_cannot_change_drawing_permissions_of_someone_elses_board(self):
        owner, member, drawer, stranger, room = make_users_and_room()
        self.client.force_login(stranger)
        self.client.post(reverse('my'), {
            '_method': 'PATCH', 'board_id': str(room.room_name), 'users': [str(stranger.pk)]})
        self.assertEqual(set(room.users_that_can_draw.all()), {drawer})

    def test_owner_can_change_drawing_permissions(self):
        owner, member, drawer, stranger, room = make_users_and_room()
        self.client.force_login(owner)
        self.client.post(reverse('my'), {
            '_method': 'PATCH', 'board_id': str(room.room_name), 'users': [str(member.pk)]})
        self.assertEqual(set(room.users_that_can_draw.all()), {member})


class ApiAccessTests(TestCase):
    def test_get_record_of_other_room_is_not_found(self):
        owner, member, drawer, stranger, room = make_users_and_room()
        other_room = ExcalidrawRoom.objects.create(user_room_name='cudza', room_created_by=stranger)
        rec = ExcalidrawLogRecord(room_name=other_room.room_name, event_type='full_sync')
        rec.content = [{'id': 'tajne'}]
        rec.save()
        self.client.force_login(owner)
        url = reverse('api-1:get_record', kwargs={'room_name': str(room.room_name), 'pk': rec.pk})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_put_file_rejects_remote_url(self):
        owner, member, drawer, stranger, room = make_users_and_room()
        self.client.force_login(owner)
        url = reverse('api-1:put_file', kwargs={'room_name': str(room.room_name), 'file_id': 'f1'})
        resp = self.client.put(url, data={
            'id': 'f1', 'created': 1, 'mimeType': 'image/png',
            'dataURL': 'http://169.254.169.254/latest/meta-data/x.png'}, content_type='application/json')
        self.assertEqual(resp.status_code, 400)


@override_settings(CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class CollaborationConsumerAccessTests(TransactionTestCase):
    async def connect(self, user, room):
        comm = WebsocketCommunicator(URLRouter(urls_ws.urlpatterns), f'{room.room_name}/collaborate')
        comm.scope['user'] = user
        connected, _ = await comm.connect()
        return comm, connected

    async def save_room(self, comm):
        await comm.send_json_to({'eventtype': 'save_room', 'elements': [el('zly', version=99)]})
        await comm.receive_nothing(timeout=0.3)

    async def element_ids(self, room):
        r = await sync_to_async(ExcalidrawRoom.objects.get)(pk=room.pk)
        return [e['id'] for e in r.elements]

    async def test_stranger_is_rejected_and_cannot_save(self):
        owner, member, drawer, stranger, room = await sync_to_async(make_users_and_room)()
        comm, connected = await self.connect(stranger, room)
        self.assertEqual(await comm.receive_json_from(), {'eventtype': 'login_required'})
        out = await comm.receive_output()
        self.assertEqual(out['type'], 'websocket.close')
        await comm.disconnect()
        self.assertEqual(await self.element_ids(room), ['a'])

    async def test_read_only_member_cannot_save(self):
        owner, member, drawer, stranger, room = await sync_to_async(make_users_and_room)()
        comm, connected = await self.connect(member, room)
        self.assertTrue(connected)
        await self.save_room(comm)
        await comm.disconnect()
        self.assertEqual(await self.element_ids(room), ['a'])

    async def test_owner_and_drawer_can_save(self):
        owner, member, drawer, stranger, room = await sync_to_async(make_users_and_room)()
        for user in (owner, drawer):
            await sync_to_async(ExcalidrawRoom.objects.filter(pk=room.pk).update)(
                _elements=ExcalidrawRoom(elements=[])._elements)
            comm, connected = await self.connect(user, room)
            self.assertTrue(connected)
            await self.save_room(comm)
            await comm.disconnect()
            self.assertEqual(await self.element_ids(room), ['zly'], user.username)

    async def test_unknown_room_is_rejected(self):
        owner, *_ = await sync_to_async(make_users_and_room)()
        comm = WebsocketCommunicator(URLRouter(urls_ws.urlpatterns), 'not-a-uuid/collaborate')
        comm.scope['user'] = owner
        await comm.connect()
        self.assertEqual(await comm.receive_json_from(), {'eventtype': 'login_required'})
        await comm.disconnect()
# endregion


# region scalanie zapisu tablicy
from draw.utils import merge_elements  # noqa: E402


class MergeElementsTests(SimpleTestCase):
    def ids(self, elements):
        return [e['id'] for e in elements]

    def test_no_missing_returns_incoming(self):
        incoming = [el('a', version=2), el('b')]
        self.assertEqual(merge_elements([el('a'), el('b')], incoming), incoming)

    def test_keeps_elements_unknown_to_client_in_z_order(self):
        stored = [el('a'), el('agent1'), el('b'), el('agent2')]
        merged = merge_elements(stored, [el('a'), el('b'), el('c')])
        self.assertEqual(self.ids(merged), ['a', 'agent1', 'b', 'agent2', 'c'])

    def test_missing_before_first_known_go_to_start(self):
        merged = merge_elements([el('x'), el('a')], [el('a')])
        self.assertEqual(self.ids(merged), ['x', 'a'])

    def test_client_version_wins_for_known_elements(self):
        merged = merge_elements([el('a', version=1)], [el('a', deleted=True, version=2)])
        self.assertTrue(merged[0]['isDeleted'])

    def test_empty_client_scene_keeps_everything_fast(self):
        stored = [el(str(i)) for i in range(50_000)]
        merged = merge_elements(stored, [])
        self.assertEqual(len(merged), 50_000)


@override_settings(CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class SaveRoomMergeTests(TransactionTestCase):
    async def save(self, user, room, elements):
        comm = WebsocketCommunicator(URLRouter(urls_ws.urlpatterns), f'{room.room_name}/collaborate')
        comm.scope['user'] = user
        await comm.connect()
        await comm.send_json_to({'eventtype': 'save_room', 'elements': elements})
        await comm.receive_nothing(timeout=0.3)
        await comm.disconnect()
        r = await sync_to_async(ExcalidrawRoom.objects.get)(pk=room.pk)
        return r.elements

    async def set_elements(self, room, elements):
        def _set():
            room.elements = elements
            room.save()
        await sync_to_async(_set)()

    async def test_element_unknown_to_client_survives_save(self):
        owner, member, drawer, stranger, room = await sync_to_async(make_users_and_room)()
        await self.set_elements(room, [el('a'), el('od-agenta')])
        stored = await self.save(owner, room, [el('a', version=2)])
        self.assertEqual([e['id'] for e in stored], ['a', 'od-agenta'])
        self.assertEqual(stored[0]['version'], 2)

    async def test_deleted_element_is_not_resurrected(self):
        owner, member, drawer, stranger, room = await sync_to_async(make_users_and_room)()
        await self.set_elements(room, [el('a', version=1)])
        stored = await self.save(owner, room, [el('a', deleted=True, version=2)])
        self.assertTrue(stored[0]['isDeleted'])

    async def test_older_version_from_client_is_ignored(self):
        owner, member, drawer, stranger, room = await sync_to_async(make_users_and_room)()
        await self.set_elements(room, [el('a', version=5)])
        stored = await self.save(owner, room, [el('a', version=3), el('nowy')])
        self.assertEqual([e['id'] for e in stored], ['a'])
        self.assertEqual(stored[0]['version'], 5)

    async def test_old_tombstones_missing_from_client_are_still_pruned(self):
        owner, member, drawer, stranger, room = await sync_to_async(make_users_and_room)()
        import time as _time
        old = int(_time.time() * 1000) - 2 * DAY
        await self.set_elements(room, [el('stary', deleted=True, updated=old), el('a')])
        stored = await self.save(owner, room, [el('a', version=2)])
        self.assertEqual([e['id'] for e in stored], ['a'])
# endregion


# region poprawki: domyslna nazwa tablicy, replay
from unittest import mock  # noqa: E402

from collab import consumers  # noqa: E402


class DefaultRoomNameTests(TestCase):
    def test_each_new_room_gets_its_own_default_name(self):
        a = ExcalidrawRoom.objects.create()
        b = ExcalidrawRoom.objects.create()
        self.assertEqual(len(a.user_room_name), 50)
        self.assertNotEqual(a.user_room_name, b.user_room_name)


class ReplayBatchingTests(TransactionTestCase):
    def make_records(self, room_name, count):
        for i in range(count):
            r = ExcalidrawLogRecord(room_name=room_name, event_type='elements_changed')
            r.content = [el(f'e{i}')]
            r.save()

    async def test_records_are_loaded_in_batches(self):
        import uuid as _uuid
        room_name = _uuid.uuid4()
        await sync_to_async(self.make_records)(room_name, 5)

        consumer = consumers.ReplayConsumer()
        consumer.room_name = room_name
        consumer.send_json = mock.AsyncMock()
        consumer.log_record_info = await consumers.get_log_record_info_for_room(room_name)

        real = consumers.get_log_records
        with mock.patch.object(consumers, 'REPLAY_BATCH_SIZE', 2), \
                mock.patch.object(consumers, 'get_log_records', wraps=real) as fetch:
            for _ in range(5):
                await consumer.send_next_event()

        # 5 wpisow, partie po 2 -> 3 zapytania zamiast 5
        self.assertEqual(fetch.call_count, 3)
        sent = [c.args[0]['elements'][0]['id'] for c in consumer.send_json.call_args_list]
        self.assertEqual(sent, ['e0', 'e1', 'e2', 'e3', 'e4'])

    async def test_missing_record_is_skipped(self):
        import uuid as _uuid
        room_name = _uuid.uuid4()
        await sync_to_async(self.make_records)(room_name, 2)
        consumer = consumers.ReplayConsumer()
        consumer.send_json = mock.AsyncMock()
        consumer.log_record_info = await consumers.get_log_record_info_for_room(room_name)
        first_id = consumer.log_record_info[0][0]
        await sync_to_async(ExcalidrawLogRecord.objects.filter(pk=first_id).delete)()

        await consumer.send_next_event()
        await consumer.send_next_event()
        self.assertEqual(consumer.send_json.call_count, 1)
# endregion
