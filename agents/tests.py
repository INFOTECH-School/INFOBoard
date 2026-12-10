from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from collab.models import CustomUser
from agents.models import AgentToken, TokenLimitExceeded, hash_token


class AgentTokenModelTests(TestCase):
    def setUp(self):
        self.user = CustomUser.objects.create_user('n', password='x', is_creator=True)

    def test_token_stored_as_hash_and_ciphertext_and_revealable(self):
        token, raw = AgentToken.issue(self.user, 'Claude')
        self.assertTrue(raw.startswith('ib_' + token.prefix + '_'))
        stored = AgentToken.objects.get(pk=token.pk)
        values = [str(v) for v in stored.__dict__.values()]
        self.assertNotIn(raw, values)
        self.assertEqual(stored.token_hash, hash_token(raw))
        self.assertEqual(stored.reveal(), raw)

    def test_reveal_fails_gracefully_with_other_secret_key(self):
        token, raw = AgentToken.issue(self.user, 'Claude')
        with self.settings(SECRET_KEY='inny-klucz-po-rotacji'):
            self.assertIsNone(AgentToken.objects.get(pk=token.pk).reveal())

    def test_revoke_deletes(self):
        token, raw = AgentToken.issue(self.user, 'Claude')
        token.revoke()
        self.assertFalse(AgentToken.objects.filter(pk=token.pk).exists())

    def test_authenticate_active_token(self):
        token, raw = AgentToken.issue(self.user, 'Claude')
        self.assertEqual(AgentToken.authenticate(raw), token)
        self.assertIsNotNone(AgentToken.objects.get(pk=token.pk).last_used_at)

    def test_wrong_and_revoked_tokens_fail(self):
        token, raw = AgentToken.issue(self.user, 'Claude')
        self.assertIsNone(AgentToken.authenticate(raw + 'x'))
        self.assertIsNone(AgentToken.authenticate('nie-token'))
        self.assertIsNone(AgentToken.authenticate(None))
        token.revoke()
        self.assertIsNone(AgentToken.authenticate(raw))

    def test_inactive_user_token_fails(self):
        token, raw = AgentToken.issue(self.user, 'Claude')
        self.user.is_active = False
        self.user.save()
        self.assertIsNone(AgentToken.authenticate(raw))

    def test_limit_of_active_tokens(self):
        tokens = [AgentToken.issue(self.user, f't{i}')[0] for i in range(AgentToken.MAX_ACTIVE_PER_USER)]
        with self.assertRaises(TokenLimitExceeded):
            AgentToken.issue(self.user, 'za duzo')
        tokens[0].revoke()
        AgentToken.issue(self.user, 'teraz mozna')

    def test_last_used_updated_at_most_once_a_minute(self):
        token, raw = AgentToken.issue(self.user, 'Claude')
        AgentToken.authenticate(raw)
        first = AgentToken.objects.get(pk=token.pk).last_used_at
        AgentToken.authenticate(raw)
        self.assertEqual(AgentToken.objects.get(pk=token.pk).last_used_at, first)
        AgentToken.objects.filter(pk=token.pk).update(last_used_at=first - timedelta(minutes=2))
        AgentToken.authenticate(raw)
        self.assertGreater(AgentToken.objects.get(pk=token.pk).last_used_at, first - timedelta(minutes=1))
        self.assertLessEqual(AgentToken.objects.get(pk=token.pk).last_used_at, timezone.now())


from django.test import SimpleTestCase  # noqa: E402

from agents.elements import (ElementError, MAX_ELEMENTS_PER_CALL, build_elements,  # noqa: E402
                             mark_deleted, simplify)

COMMON_KEYS = {'id', 'type', 'x', 'y', 'width', 'height', 'angle', 'strokeColor', 'backgroundColor', 'fillStyle',
               'strokeWidth', 'strokeStyle', 'roundness', 'roughness', 'opacity', 'seed', 'version', 'versionNonce',
               'isDeleted', 'groupIds', 'frameId', 'boundElements', 'updated', 'link', 'locked'}
TEXT_KEYS = {'fontSize', 'fontFamily', 'text', 'baseline', 'textAlign', 'verticalAlign', 'containerId',
             'originalText', 'lineHeight'}
LINEAR_KEYS = {'points', 'lastCommittedPoint', 'startBinding', 'endBinding', 'startArrowhead', 'endArrowhead'}


class BuildElementsTests(SimpleTestCase):
    def test_each_shape_has_all_fields(self):
        for t in ('rectangle', 'ellipse', 'diamond'):
            (el,) = build_elements([{'type': t, 'x': 0, 'y': 0, 'width': 100, 'height': 50}], [])
            self.assertTrue(COMMON_KEYS <= set(el), t)
            self.assertEqual(el['type'], t)

    def test_text_element(self):
        (el,) = build_elements([{'type': 'text', 'x': 10, 'y': 20, 'text': 'Zadanie 1\ndrugi wiersz'}], [])
        self.assertTrue(COMMON_KEYS | TEXT_KEYS <= set(el))
        self.assertIsNone(el['containerId'])
        self.assertGreater(el['height'], 20)

    def test_shape_with_label_is_bound_text(self):
        shape, label = build_elements([{'type': 'rectangle', 'x': 0, 'y': 0, 'width': 200, 'height': 80,
                                        'text': 'Zadanie 1'}], [])
        self.assertEqual(label['containerId'], shape['id'])
        self.assertEqual(shape['boundElements'], [{'id': label['id'], 'type': 'text'}])

    def test_arrow_between_new_shapes_by_ref(self):
        a, b, arrow = build_elements([
            {'type': 'rectangle', 'x': 0, 'y': 0, 'width': 100, 'height': 50, 'ref': 'a'},
            {'type': 'rectangle', 'x': 300, 'y': 0, 'width': 100, 'height': 50, 'ref': 'b'},
            {'type': 'arrow', 'from': 'a', 'to': 'b'},
        ], [])
        self.assertTrue(COMMON_KEYS | LINEAR_KEYS <= set(arrow))
        self.assertEqual(arrow['startBinding']['elementId'], a['id'])
        self.assertEqual(arrow['endBinding']['elementId'], b['id'])
        self.assertIn({'id': arrow['id'], 'type': 'arrow'}, a['boundElements'])
        self.assertGreater(arrow['points'][1][0], 0)

    def test_arrow_to_existing_element_updates_it(self):
        existing = build_elements([{'type': 'ellipse', 'x': 500, 'y': 500, 'width': 50, 'height': 50}], [])
        new = build_elements([{'type': 'text', 'x': 0, 'y': 0, 'text': 'start', 'ref': 's'},
                              {'type': 'arrow', 'from': 's', 'to': existing[0]['id']}], existing)
        updated = [e for e in new if e['id'] == existing[0]['id']]
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]['version'], existing[0]['version'] + 1)
        self.assertIsNone(existing[0]['boundElements'])  # oryginal nietkniety

    def test_line_from_points(self):
        (line,) = build_elements([{'type': 'line', 'points': [[10, 10], [110, 60], [210, 10]]}], [])
        self.assertEqual(line['x'], 10)
        self.assertEqual(line['points'][0], [0, 0])
        self.assertEqual(line['width'], 200)

    def test_errors_point_to_element(self):
        cases = [
            ([{'type': 'triangle', 'x': 0, 'y': 0}], 0),
            ([{'type': 'text', 'x': 0, 'y': 0, 'text': 'ok'}, {'type': 'rectangle', 'x': 0, 'y': 0}], 1),
            ([{'type': 'rectangle', 'x': 'a', 'y': 0, 'width': 1, 'height': 1}], 0),
            ([{'type': 'arrow', 'from': 'nie-ma', 'to': 'tez-nie'}], 0),
            ([{'type': 'rectangle', 'x': 0, 'y': 0, 'width': 10, 'height': 10, 'strokeColor': 'red;x'}], 0),
            ([{'type': 'line', 'points': [[0, 0]]}], 0),
        ]
        for specs, index in cases:
            with self.subTest(specs=specs), self.assertRaises(ElementError) as ctx:
                build_elements(specs, [])
            self.assertEqual(ctx.exception.index, index)

    def test_limit_per_call(self):
        specs = [{'type': 'text', 'x': 0, 'y': i, 'text': 'x'} for i in range(MAX_ELEMENTS_PER_CALL + 1)]
        with self.assertRaises(ElementError):
            build_elements(specs, [])
        self.assertEqual(len(build_elements(specs[:MAX_ELEMENTS_PER_CALL], [])), MAX_ELEMENTS_PER_CALL)


class SimplifyAndDeleteTests(SimpleTestCase):
    def test_simplify_merges_labels_and_skips_deleted(self):
        elements = build_elements([
            {'type': 'rectangle', 'x': 0, 'y': 0, 'width': 100, 'height': 50, 'text': 'A', 'ref': 'a'},
            {'type': 'rectangle', 'x': 300, 'y': 0, 'width': 100, 'height': 50, 'ref': 'b'},
            {'type': 'arrow', 'from': 'a', 'to': 'b'},
        ], [])
        elements[1] = dict(elements[1], isDeleted=False)
        gone = dict(elements[2], isDeleted=True)
        items, truncated = simplify(elements[:2] + [gone] + elements[3:])
        self.assertFalse(truncated)
        self.assertEqual(items[0]['text'], 'A')
        self.assertEqual({i['type'] for i in items}, {'rectangle', 'arrow'})
        arrow = [i for i in items if i['type'] == 'arrow'][0]
        self.assertEqual(arrow['from'], elements[0]['id'])

    def test_simplify_truncates(self):
        elements = build_elements([{'type': 'text', 'x': 0, 'y': i, 'text': 'x'} for i in range(10)], [])
        items, truncated = simplify(elements, limit=3)
        self.assertEqual(len(items), 3)
        self.assertTrue(truncated)

    def test_mark_deleted_includes_label(self):
        shape, label = build_elements([{'type': 'rectangle', 'x': 0, 'y': 0, 'width': 10, 'height': 10,
                                        'text': 'x'}], [])
        changed, missing = mark_deleted([shape, label], [shape['id'], 'nie-ma'])
        self.assertEqual({e['id'] for e in changed}, {shape['id'], label['id']})
        self.assertTrue(all(e['isDeleted'] and e['version'] == 2 for e in changed))
        self.assertEqual(missing, ['nie-ma'])


# region API agentow
import json  # noqa: E402

from asgiref.sync import async_to_sync  # noqa: E402
from channels.layers import get_channel_layer  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.test import override_settings  # noqa: E402

from collab.models import BoardGroups, ExcalidrawLogRecord, ExcalidrawRoom  # noqa: E402

TEST_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
TEST_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}


@override_settings(CACHES=TEST_CACHE, CHANNEL_LAYERS=TEST_LAYERS)
class AgentApiTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.teacher = CustomUser.objects.create_user('nauczyciel', password='x', is_creator=True,
                                                      first_name='Jan', last_name='Kowalski')
        self.other_teacher = CustomUser.objects.create_user('inny', password='x', is_creator=True)
        self.drawer = CustomUser.objects.create_user('rysujacy', password='x', first_name='Ola')
        self.viewer = CustomUser.objects.create_user('ogladajacy', password='x')
        self.outsider = CustomUser.objects.create_user('obcy', password='x')
        self.room = ExcalidrawRoom.objects.create(user_room_name='Funkcje kwadratowe', room_created_by=self.teacher)
        self.group = BoardGroups.objects.create(class_name='1A', class_year=2026, owner=self.teacher)
        self.group.boards.add(self.room)
        self.group.users.add(self.drawer, self.viewer)
        self.room.users_that_can_draw.add(self.drawer)
        self.foreign_room = ExcalidrawRoom.objects.create(user_room_name='Cudza tablica', room_created_by=self.other_teacher)
        self.foreign_group = BoardGroups.objects.create(class_name='2B', owner=self.other_teacher)
        self.tokens = {}
        for user in (self.teacher, self.drawer, self.viewer, self.outsider, self.other_teacher):
            self.tokens[user.username] = AgentToken.issue(user, 'test')[1]

    def call(self, method, path, user='nauczyciel', data=None, token=None):
        headers = {}
        if token is not False:
            headers['HTTP_AUTHORIZATION'] = f'Bearer {token or self.tokens[user]}'
        fn = getattr(self.client, method)
        if data is not None:
            return fn('/api/agent' + path, data=json.dumps(data), content_type='application/json', **headers)
        return fn('/api/agent' + path, **headers)


class AgentAuthTests(AgentApiTestCase):
    def test_me_with_valid_token(self):
        resp = self.call('get', '/me')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['username'], 'nauczyciel')
        self.assertTrue(resp.json()['is_teacher'])

    def test_missing_wrong_and_revoked_token_same_401(self):
        token = AgentToken.objects.get(user=self.teacher)
        token.revoke()
        bodies = [self.call('get', '/me', token=False), self.call('get', '/me', token='ib_zly_token'),
                  self.call('get', '/me')]
        self.assertEqual({r.status_code for r in bodies}, {401})
        self.assertEqual(len({r.content for r in bodies}), 1)

    def test_token_does_not_log_into_panel(self):
        resp = self.client.get('/group', HTTP_AUTHORIZATION=f'Bearer {self.tokens["nauczyciel"]}')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('login', resp['Location'])

    def test_session_does_not_authenticate_agent_api(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get('/api/agent/me').status_code, 401)

    def test_rate_limit(self):
        for _ in range(60):
            self.assertEqual(self.call('get', '/me').status_code, 200)
        resp = self.call('get', '/me')
        self.assertEqual(resp.status_code, 429)
        self.assertIn('Retry-After', resp)


class AgentBoardTests(AgentApiTestCase):
    def test_list_boards_by_role(self):
        teacher = self.call('get', '/boards').json()
        self.assertEqual([b['name'] for b in teacher['own']], ['Funkcje kwadratowe'])
        self.assertEqual(teacher['own'][0]['access'], 'edit')
        drawer = self.call('get', '/boards', user='rysujacy').json()
        self.assertEqual([(b['name'], b['access']) for b in drawer['shared']], [('Funkcje kwadratowe', 'view')])
        self.assertTrue(drawer['shared'][0]['can_draw_in_browser'])
        viewer = self.call('get', '/boards', user='ogladajacy').json()
        self.assertEqual([b['access'] for b in viewer['shared']], ['view'])
        self.assertEqual(self.call('get', '/boards', user='obcy').json(), {'own': [], 'shared': []})

    def test_archived_list_only_on_request(self):
        self.room.archive()
        self.assertEqual(self.call('get', '/boards').json()['own'], [])
        self.assertEqual(len(self.call('get', '/boards?archived=true').json()['own']), 1)

    def test_create_rename_archive(self):
        resp = self.call('post', '/boards', data={'name': 'Ciągi arytmetyczne'})
        self.assertEqual(resp.status_code, 201)
        board_id = resp.json()['id']
        self.assertTrue(ExcalidrawRoom.objects.filter(room_name=board_id, room_created_by=self.teacher).exists())
        self.assertEqual(self.call('patch', f'/boards/{board_id}', data={'name': 'Ciągi - zadania'}).status_code, 200)
        self.assertEqual(self.call('post', f'/boards/{board_id}/archive').status_code, 200)
        self.assertIsNotNone(ExcalidrawRoom.objects.get(room_name=board_id).archived_at)

    def test_create_rules(self):
        self.assertEqual(self.call('post', '/boards', data={'name': 'abc'}).status_code, 400)
        self.assertEqual(self.call('post', '/boards', user='rysujacy', data={'name': 'Moja tablica'}).status_code, 403)

    def test_no_board_deletion_endpoint(self):
        self.assertIn(self.call('delete', f'/boards/{self.room.room_name}').status_code, (404, 405))
        self.assertTrue(ExcalidrawRoom.objects.filter(pk=self.room.pk).exists())

    def test_read_board_permissions(self):
        self.room.elements = build_elements([{'type': 'text', 'x': 0, 'y': 0, 'text': 'Zadanie 1'}], [])
        self.room.save()
        for user in ('nauczyciel', 'rysujacy', 'ogladajacy'):
            resp = self.call('get', f'/boards/{self.room.room_name}', user=user)
            self.assertEqual(resp.status_code, 200, user)
            self.assertEqual(resp.json()['elements'][0]['text'], 'Zadanie 1')
        self.assertEqual(self.call('get', f'/boards/{self.room.room_name}', user='obcy').status_code, 404)
        self.assertEqual(self.call('get', f'/boards/{self.foreign_room.room_name}').status_code, 404)
        self.assertEqual(self.call('get', '/boards/nie-uuid').status_code, 404)

    def test_add_elements_saves_logs_and_broadcasts(self):
        layer = get_channel_layer()
        channel = async_to_sync(layer.new_channel)()
        async_to_sync(layer.group_add)(f'draw_room_{self.room.room_name}', channel)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.call('post', f'/boards/{self.room.room_name}/elements', data={'elements': [
                {'type': 'rectangle', 'x': 0, 'y': 0, 'width': 200, 'height': 80, 'text': 'Zadanie 1', 'ref': 'z1'},
                {'type': 'rectangle', 'x': 400, 'y': 0, 'width': 200, 'height': 80, 'text': 'Zadanie 2', 'ref': 'z2'},
                {'type': 'arrow', 'from': 'z1', 'to': 'z2'},
            ]})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.json()['ids']), 5)
        stored = ExcalidrawRoom.objects.get(pk=self.room.pk).elements
        self.assertEqual(len(stored), 5)
        message = async_to_sync(layer.receive)(channel)
        self.assertEqual(message['type'], 'notify_client')
        self.assertEqual(message['notification']['eventtype'], 'elements_changed')
        self.assertEqual(len(message['notification']['elements']), 5)
        self.assertEqual(message['notification']['elements'][0]['parent'], '^')
        self.assertTrue(message['sender'].startswith('agent:'))
        record = ExcalidrawLogRecord.objects.get(room_name=self.room.room_name)
        self.assertEqual(record.user, self.teacher)

    def test_students_are_read_only_even_with_drawing_permission(self):
        spec = {'elements': [{'type': 'text', 'x': 0, 'y': 0, 'text': 'hej'}]}
        url = f'/boards/{self.room.room_name}/elements'
        for user in ('rysujacy', 'ogladajacy'):
            resp = self.call('post', url, user=user, data=spec)
            self.assertEqual(resp.status_code, 403, user)
            self.assertIn('tylko odczytywać', resp.json()['detail'])
        self.call('post', url, data=spec)  # nauczyciel moze
        element_id = ExcalidrawRoom.objects.get(pk=self.room.pk).elements[0]['id']
        resp = self.call('post', url + '/delete', user='rysujacy', data={'ids': [element_id]})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(len([e for e in ExcalidrawRoom.objects.get(pk=self.room.pk).elements
                              if not e['isDeleted']]), 1)
        # odczyt dla ucznia dziala
        self.assertEqual(self.call('get', f'/boards/{self.room.room_name}', user='ogladajacy').status_code, 200)

    def test_student_cannot_read_boards_outside_own_groups(self):
        other_group = BoardGroups.objects.create(class_name='3C', owner=self.teacher)
        hidden = ExcalidrawRoom.objects.create(user_room_name='Inna klasa', room_created_by=self.teacher)
        other_group.boards.add(hidden)
        self.assertEqual(self.call('get', f'/boards/{hidden.room_name}', user='ogladajacy').status_code, 404)
        names = [b['name'] for b in self.call('get', '/boards', user='ogladajacy').json()['shared']]
        self.assertNotIn('Inna klasa', names)

    def test_invalid_element_changes_nothing(self):
        resp = self.call('post', f'/boards/{self.room.room_name}/elements', data={'elements': [
            {'type': 'text', 'x': 0, 'y': 0, 'text': 'ok'}, {'type': 'gwiazda', 'x': 0, 'y': 0}]})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('#1', resp.json()['detail'])
        self.assertEqual(ExcalidrawRoom.objects.get(pk=self.room.pk).elements, [])

    def test_too_many_elements(self):
        spec = {'elements': [{'type': 'text', 'x': 0, 'y': i, 'text': 'x'} for i in range(201)]}
        self.assertEqual(self.call('post', f'/boards/{self.room.room_name}/elements', data=spec).status_code, 400)

    def test_delete_elements(self):
        ids = self.call('post', f'/boards/{self.room.room_name}/elements', data={'elements': [
            {'type': 'ellipse', 'x': 0, 'y': 0, 'width': 50, 'height': 50, 'text': 'o'}]}).json()['ids']
        resp = self.call('post', f'/boards/{self.room.room_name}/elements/delete', data={'ids': [ids[0], 'nie-ma']})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['not_found'], ['nie-ma'])
        self.assertEqual(self.call('get', f'/boards/{self.room.room_name}').json()['elements'], [])

    def test_set_drawers_only_group_members(self):
        url = f'/boards/{self.room.room_name}/drawers'
        self.assertEqual(self.call('put', url, data={'user_ids': [str(self.viewer.pk)]}).status_code, 200)
        self.assertEqual(set(self.room.users_that_can_draw.all()), {self.viewer})
        self.assertEqual(self.call('put', url, data={'user_ids': [str(self.outsider.pk)]}).status_code, 400)
        self.assertEqual(set(self.room.users_that_can_draw.all()), {self.viewer})
        self.assertEqual(self.call('put', url, user='rysujacy', data={'user_ids': []}).status_code, 404)


class AgentGroupTests(AgentApiTestCase):
    def test_list_groups(self):
        teacher = self.call('get', '/groups').json()
        self.assertEqual(teacher['own'][0]['join_code'], self.group.code)
        self.assertEqual(teacher['own'][0]['students_count'], 2)
        student = self.call('get', '/groups', user='ogladajacy').json()
        self.assertEqual(student['own'], [])
        self.assertNotIn('join_code', student['member'][0])

    def test_group_details_by_role(self):
        owner = self.call('get', f'/groups/{self.group.group_id}').json()
        students = {s['username']: s for s in owner['students']}
        self.assertEqual(set(students), {'rysujacy', 'ogladajacy'})
        self.assertEqual(students['rysujacy']['can_draw_on'], [str(self.room.room_name)])
        self.assertEqual(owner['boards'][0]['name'], 'Funkcje kwadratowe')
        member = self.call('get', f'/groups/{self.group.group_id}', user='ogladajacy').json()
        self.assertNotIn('students', member)
        self.assertNotIn('join_code', member)
        self.assertEqual(len(member['boards']), 1)
        self.assertEqual(self.call('get', f'/groups/{self.group.group_id}', user='obcy').status_code, 404)
        self.assertEqual(self.call('get', f'/groups/{self.foreign_group.group_id}').status_code, 404)

    def test_archived_groups(self):
        self.group.archive()
        self.assertEqual(self.call('get', '/groups').json()['own'], [])
        archived = self.call('get', '/groups/archived').json()['groups']
        self.assertEqual(archived[0]['name'], '1A 2026')
        self.assertEqual(self.call('get', '/groups/archived', user='ogladajacy').status_code, 403)

    def test_create_group_and_assign(self):
        resp = self.call('post', '/groups', data={'class_name': '3aT', 'class_year': 2026})
        self.assertEqual(resp.status_code, 201)
        group_id = resp.json()['id']
        self.assertTrue(resp.json()['join_code'])
        url = f'/groups/{group_id}/boards'
        self.assertEqual(self.call('post', url, data={'board_id': str(self.room.room_name)}).status_code, 200)
        self.assertIn(self.room, BoardGroups.objects.get(group_id=group_id).boards.all())
        self.assertEqual(self.call('delete', f'{url}/{self.room.room_name}').status_code, 200)
        self.assertNotIn(self.room, BoardGroups.objects.get(group_id=group_id).boards.all())

    def test_cannot_use_foreign_group_or_board(self):
        url = f'/groups/{self.foreign_group.group_id}/boards'
        self.assertEqual(self.call('post', url, data={'board_id': str(self.room.room_name)}).status_code, 404)
        url = f'/groups/{self.group.group_id}/boards'
        self.assertEqual(self.call('post', url, data={'board_id': str(self.foreign_room.room_name)}).status_code, 404)
        self.assertEqual(self.call('post', '/groups', user='ogladajacy',
                                   data={'class_name': 'x', 'class_year': 2026}).status_code, 403)

    def test_no_irreversible_group_operations(self):
        self.assertIn(self.call('delete', f'/groups/{self.group.group_id}').status_code, (404, 405))
        self.assertIn(self.call('delete', f'/groups/{self.group.group_id}/students/{self.viewer.pk}').status_code,
                      (404, 405))
        self.assertTrue(BoardGroups.objects.filter(pk=self.group.pk).exists())
        self.assertEqual(self.group.users.count(), 2)
# endregion


from django.test import TransactionTestCase  # noqa: E402


@override_settings(CHANNEL_LAYERS=TEST_LAYERS)
class TokenDoesNotOpenWebSocketTests(TransactionTestCase):
    def test_websocket_ignores_bearer_token(self):
        from channels.routing import URLRouter
        from channels.testing import WebsocketCommunicator
        from django.contrib.auth.models import AnonymousUser
        from collab import urls_ws

        teacher = CustomUser.objects.create_user('n', password='x', is_creator=True)
        room = ExcalidrawRoom.objects.create(user_room_name='Tablica testowa', room_created_by=teacher)
        _, raw = AgentToken.issue(teacher, 't')

        async def run():
            comm = WebsocketCommunicator(URLRouter(urls_ws.urlpatterns), f'{room.room_name}/collaborate',
                                         headers=[(b'authorization', f'Bearer {raw}'.encode())])
            comm.scope['user'] = AnonymousUser()
            await comm.connect()
            message = await comm.receive_json_from()
            await comm.disconnect()
            return message

        self.assertEqual(async_to_sync(run)(), {'eventtype': 'login_required'})


# region obraz tablicy (pismo odreczne)
import base64  # noqa: E402
import io  # noqa: E402

from PIL import Image as PilImage  # noqa: E402

from agents.render import EmptyBoard, render_png  # noqa: E402


def freedraw(x, y, points, **extra):
    """Element "freedraw" jak z Excalidraw: punkty wzgledem x/y."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return {'id': f'fd{x}-{y}', 'type': 'freedraw', 'x': x, 'y': y, 'width': max(xs) - min(xs),
            'height': max(ys) - min(ys), 'points': points, 'strokeColor': '#1e1e1e', 'strokeWidth': 1,
            'isDeleted': False, **extra}


def dark_pixels(png: bytes) -> int:
    image = PilImage.open(io.BytesIO(png)).convert('L')
    return sum(1 for value in image.getdata() if value < 128)


class RenderTests(SimpleTestCase):
    def test_freedraw_strokes_are_drawn(self):
        png = render_png([freedraw(100, 100, [[0, 0], [50, 80], [100, 0]])])
        image = PilImage.open(io.BytesIO(png))
        self.assertEqual(image.format, 'PNG')
        self.assertGreater(dark_pixels(png), 50)

    def test_deleted_elements_are_skipped(self):
        visible = freedraw(0, 0, [[0, 0], [100, 0]])
        gone = freedraw(0, 50, [[0, 0], [100, 0]], isDeleted=True)
        self.assertEqual(dark_pixels(render_png([visible, gone])), dark_pixels(render_png([visible])))

    def test_single_point_dot_is_drawn(self):
        self.assertGreater(dark_pixels(render_png([freedraw(0, 0, [[0, 0]])])), 0)

    def test_tiny_stroke_is_drawn_as_visible_dot(self):
        dot = freedraw(0, 0, [[0, 0], [0.01, 0.02], [0.02, 0.01]])
        line = freedraw(0, 100, [[0, 0], [100, 0]])
        self.assertGreater(dark_pixels(render_png([line, dot])) - dark_pixels(render_png([line])), 15)

    def test_large_board_is_scaled_down(self):
        png = render_png([freedraw(0, 0, [[0, 0], [20000, 5000]])])
        self.assertLessEqual(max(PilImage.open(io.BytesIO(png)).size), 1600)

    def test_mixed_elements_and_bad_colors_do_not_fail(self):
        elements = build_elements([
            {'type': 'rectangle', 'x': 0, 'y': 0, 'width': 100, 'height': 50, 'text': 'Zadanie ąę', 'ref': 'a'},
            {'type': 'ellipse', 'x': 300, 'y': 0, 'width': 100, 'height': 50, 'ref': 'b'},
            {'type': 'diamond', 'x': 0, 'y': 200, 'width': 80, 'height': 80},
            {'type': 'arrow', 'from': 'a', 'to': 'b'},
        ], [])
        elements.append(freedraw(0, 400, [[0, 0], [30, 30]], strokeColor='nie-kolor', angle=0.5))
        elements.append({'id': 'img', 'type': 'image', 'x': 500, 'y': 500, 'width': 50, 'height': 50})
        self.assertGreater(dark_pixels(render_png(elements)), 0)

    def test_empty_board(self):
        with self.assertRaises(EmptyBoard):
            render_png([])
        with self.assertRaises(EmptyBoard):
            render_png([freedraw(0, 0, [[0, 0], [1, 1]], isDeleted=True)])


class AgentBoardImageTests(AgentApiTestCase):
    def test_image_for_everyone_with_access(self):
        self.room.elements = [freedraw(0, 0, [[0, 0], [40, 60], [80, 0]])]
        self.room.save()
        for user in ('nauczyciel', 'rysujacy', 'ogladajacy'):
            resp = self.call('get', f'/boards/{self.room.room_name}/image', user=user)
            self.assertEqual(resp.status_code, 200, user)
            body = resp.json()
            self.assertEqual(body['mimeType'], 'image/png')
            self.assertGreater(dark_pixels(base64.b64decode(body['data'])), 0)
        self.assertEqual(self.call('get', f'/boards/{self.room.room_name}/image', user='obcy').status_code, 404)
        self.assertEqual(self.call('get', f'/boards/{self.foreign_room.room_name}/image').status_code, 404)

    def test_empty_board_gives_400(self):
        resp = self.call('get', f'/boards/{self.room.room_name}/image')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('pusta', resp.json()['detail'])

    def test_read_board_points_to_image_for_handwriting(self):
        self.room.elements = [freedraw(0, 0, [[0, 0], [10, 10]])]
        self.room.save()
        self.assertIn('/image', self.call('get', f'/boards/{self.room.room_name}').json()['note'])
        self.room.elements = build_elements([{'type': 'text', 'x': 0, 'y': 0, 'text': 'x'}], [])
        self.room.save()
        self.assertNotIn('/image', self.call('get', f'/boards/{self.room.room_name}').json()['note'])
