from django.test import TestCase
from django.urls import reverse

from collab.models import BoardGroups, CustomUser, ExcalidrawRoom


class PanelPagesRenderTests(TestCase):
    """Kazda strona panelu renderuje sie dla nauczyciela i ucznia (z danymi i bez)."""

    def setUp(self):
        self.teacher = CustomUser.objects.create_user(
            'nauczyciel', password='x', is_creator=True, first_name='Jan', last_name='Kowalski')
        self.student = CustomUser.objects.create_user('uczen', password='x', first_name='Ala')
        self.room = ExcalidrawRoom.objects.create(user_room_name='Funkcje <b>kwadratowe</b>',
                                                  room_created_by=self.teacher)
        self.group = BoardGroups.objects.create(class_name='1A', class_year=2026, owner=self.teacher)
        self.group.boards.add(self.room)
        self.group.users.add(self.student)
        self.room.users_that_can_draw.add(self.student)

    def get_ok(self, name, **kwargs):
        resp = self.client.get(reverse(name, kwargs=kwargs or None))
        self.assertEqual(resp.status_code, 200, name)
        return resp.content.decode()

    def test_teacher_pages(self):
        self.client.force_login(self.teacher)
        for name in ('my', 'my_board_groups', 'archived', 'archived_groups', 'shared', 'shared_board_groups'):
            html = self.get_ok(name)
            self.assertIn('ui-sidenav', html)
        # nazwa tablicy jest escapowana
        html = self.get_ok('my')
        self.assertIn('Funkcje &lt;b&gt;kwadratowe&lt;/b&gt;', html)
        # okno "Kto moze rysowac" zaznacza osoby per tablica
        self.assertIn(f'data-board-drawers="{self.student.pk}"', html)

    def test_student_pages(self):
        self.client.force_login(self.student)
        for name in ('shared', 'shared_board_groups'):
            self.get_ok(name)
        html = self.client.get(reverse('shared') + f'?group={self.group.group_id}').content.decode()
        self.assertIn('Tablice grupy 1A', html)
        self.assertIn('Możesz rysować', html)

    def test_empty_states(self):
        empty = CustomUser.objects.create_user('nowy', password='x', is_creator=True)
        self.client.force_login(empty)
        self.assertIn('Nie masz jeszcze żadnej tablicy', self.get_ok('my'))
        self.assertIn('Nie masz jeszcze żadnej grupy', self.get_ok('my_board_groups'))
        self.assertIn('Archiwum jest puste', self.get_ok('archived'))

    def test_login_page(self):
        resp = self.client.get(reverse('custom_login'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Zaloguj się', resp.content.decode())


class LoginLandingTests(TestCase):
    def setUp(self):
        self.teacher = CustomUser.objects.create_user('n', password='haslo-123', is_creator=True)
        self.student = CustomUser.objects.create_user('u', password='haslo-123')

    def login(self, username, next_url=''):
        url = reverse('custom_login') + (f'?next={next_url}' if next_url else '')
        return self.client.post(url, {'username': username, 'password': 'haslo-123'})

    def test_teacher_lands_on_own_groups(self):
        self.assertRedirects(self.login('n'), reverse('my_board_groups'))

    def test_student_lands_on_shared_groups(self):
        self.assertRedirects(self.login('u'), reverse('shared_board_groups'))

    def test_index_redirects_by_role(self):
        self.client.force_login(self.student)
        self.assertRedirects(self.client.get(reverse('index')), reverse('shared_board_groups'))

    def test_next_inside_site_is_kept(self):
        self.assertRedirects(self.login('n', reverse('archived')), reverse('archived'))

    def test_external_next_is_ignored(self):
        self.assertRedirects(self.login('n', 'https://evil.example.com/'), reverse('my_board_groups'))


class TeacherGroupBoardsTests(TestCase):
    def setUp(self):
        self.teacher = CustomUser.objects.create_user('n', password='x', is_creator=True)
        self.other = CustomUser.objects.create_user('inny', password='x', is_creator=True)
        self.in_group = ExcalidrawRoom.objects.create(user_room_name='W grupie', room_created_by=self.teacher)
        self.outside = ExcalidrawRoom.objects.create(user_room_name='Poza grupa', room_created_by=self.teacher)
        self.group = BoardGroups.objects.create(class_name='1A', owner=self.teacher)
        self.group.boards.add(self.in_group)
        self.client.force_login(self.teacher)

    def test_shows_only_boards_of_selected_group(self):
        html = self.client.get(reverse('my') + f'?group={self.group.group_id}').content.decode()
        self.assertIn('W grupie', html)
        self.assertNotIn('Poza grupa', html)
        self.assertIn('Tablice grupy 1A', html)

    def test_group_card_links_to_its_boards(self):
        html = self.client.get(reverse('my_board_groups')).content.decode()
        self.assertIn(f'?group={self.group.group_id}', html)

    def test_someone_elses_group_is_rejected(self):
        foreign = BoardGroups.objects.create(class_name='2B', owner=self.other)
        resp = self.client.get(reverse('my') + f'?group={foreign.group_id}')
        self.assertRedirects(resp, reverse('my_board_groups'))

    def test_invalid_group_id_is_rejected(self):
        self.assertRedirects(self.client.get(reverse('my') + '?group=abc'), reverse('my_board_groups'))


class SettingsViewTests(TestCase):
    def setUp(self):
        from agents.models import AgentToken
        self.AgentToken = AgentToken
        self.user = CustomUser.objects.create_user('n', password='x', is_creator=True)
        self.other = CustomUser.objects.create_user('o', password='x')
        self.client.force_login(self.user)

    def test_page_renders_for_teacher_and_student(self):
        self.assertEqual(self.client.get(reverse('settings')).status_code, 200)
        self.client.force_login(self.other)
        html = self.client.get(reverse('settings')).content.decode()
        self.assertIn('Integracje', html)
        self.assertIn('name="theme"', html)

    def test_old_integrations_url_redirects(self):
        resp = self.client.get(reverse('integrations'))
        self.assertRedirects(resp, reverse('settings') + '#integracje', fetch_redirect_response=False)

    def test_sidebar_links_account_to_settings_without_integrations_item(self):
        html = self.client.get(reverse('my_board_groups')).content.decode()
        self.assertIn(f'href="{reverse("settings")}"', html)
        self.assertNotIn('>Integracje</a>', html)

    def test_create_redirects_and_token_not_in_page_html(self):
        resp = self.client.post(reverse('settings'), {'name': 'Claude'})
        token = self.AgentToken.objects.get(user=self.user)
        self.assertRedirects(resp, f"{reverse('settings')}?token={token.pk}#integracje", fetch_redirect_response=False)
        html = self.client.get(reverse('settings')).content.decode()
        self.assertIn(token.display_prefix, html)
        self.assertNotIn(token.reveal(), html)

    def test_reveal_own_token_with_configs(self):
        token, raw = self.AgentToken.issue(self.user, 'Claude')
        resp = self.client.get(reverse('reveal_token', args=[token.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['token'], raw)
        self.assertTrue(resp.json()['mcp_url'].endswith('/mcp'))
        self.assertEqual(resp['Cache-Control'], 'no-store')

    def test_cannot_reveal_someone_elses_token(self):
        token, raw = self.AgentToken.issue(self.other, 'Cudzy')
        self.assertEqual(self.client.get(reverse('reveal_token', args=[token.pk])).status_code, 404)

    def test_rename(self):
        token, raw = self.AgentToken.issue(self.user, 'Stara')
        self.client.post(reverse('settings'), {'_method': 'RENAME', 'token_id': token.pk, 'name': 'Nowa'})
        self.assertEqual(self.AgentToken.objects.get(pk=token.pk).name, 'Nowa')

    def test_revoke_deletes_token(self):
        token, raw = self.AgentToken.issue(self.user, 'Claude')
        self.client.post(reverse('settings'), {'_method': 'REVOKE', 'token_id': token.pk})
        self.assertFalse(self.AgentToken.objects.filter(pk=token.pk).exists())
        self.assertIsNone(self.AgentToken.authenticate(raw))

    def test_cannot_revoke_someone_elses_token(self):
        token, raw = self.AgentToken.issue(self.other, 'Cudzy')
        self.client.post(reverse('settings'), {'_method': 'REVOKE', 'token_id': token.pk})
        self.assertIsNotNone(self.AgentToken.authenticate(raw))

    def test_limit_message(self):
        for i in range(self.AgentToken.MAX_ACTIVE_PER_USER):
            self.AgentToken.issue(self.user, f't{i}')
        resp = self.client.post(reverse('settings'), {'name': 'za duzo'}, follow=True)
        self.assertIn('maksymalną liczbę tokenów', resp.content.decode())

    def test_theme_and_accent_from_cookies(self):
        self.client.cookies['ib_theme'] = 'dark'
        self.client.cookies['ib_accent'] = 'rose'
        html = self.client.get(reverse('settings')).content.decode()
        self.assertIn('data-theme="dark" data-accent="rose"', html)
        self.client.cookies['ib_theme'] = '"><script>'
        html = self.client.get(reverse('settings')).content.decode()
        self.assertIn('data-theme="light"', html)


class AssetVersionTests(TestCase):
    def test_css_and_js_have_content_version(self):
        import re
        html = self.client.get(reverse('custom_login')).content.decode()
        self.assertRegex(html, r'infoboard/tokens\.css\?v=[0-9a-f]{10}')
        user = CustomUser.objects.create_user('n', password='x', is_creator=True)
        self.client.force_login(user)
        html = self.client.get(reverse('settings')).content.decode()
        self.assertEqual(len(re.findall(r'infoboard/(?:tokens|components)\.css\?v=|infoboard/panel\.js\?v=', html)), 3)


class CreateBoardInGroupTests(TestCase):
    def setUp(self):
        self.teacher = CustomUser.objects.create_user('n', password='x', is_creator=True)
        self.other = CustomUser.objects.create_user('inny', password='x', is_creator=True)
        self.group = BoardGroups.objects.create(class_name='1A', class_year=2026, owner=self.teacher)
        self.client.force_login(self.teacher)

    def test_new_board_in_group_view_is_added_to_group(self):
        resp = self.client.post(reverse('my'), {'room_name': 'Lekcja w grupie', 'in_group': str(self.group.group_id)})
        self.assertRedirects(resp, f"{reverse('my')}?group={self.group.group_id}", fetch_redirect_response=False)
        room = ExcalidrawRoom.objects.get(user_room_name='Lekcja w grupie')
        self.assertIn(room, self.group.boards.all())

    def test_new_board_without_group_is_not_assigned(self):
        resp = self.client.post(reverse('my'), {'room_name': 'Zwykla tablica'})
        self.assertRedirects(resp, reverse('my'), fetch_redirect_response=False)
        self.assertFalse(ExcalidrawRoom.objects.get(user_room_name='Zwykla tablica').boards.exists())

    def test_someone_elses_group_is_ignored(self):
        foreign = BoardGroups.objects.create(class_name='2B', owner=self.other)
        self.client.post(reverse('my'), {'room_name': 'Proba cudzej', 'in_group': str(foreign.group_id)})
        self.assertFalse(foreign.boards.exists())

    def test_actions_in_group_view_return_to_group(self):
        room = ExcalidrawRoom.objects.create(user_room_name='Do zmiany', room_created_by=self.teacher)
        self.group.boards.add(room)
        resp = self.client.post(reverse('my'), {'_method': 'PUT', 'room_name': str(room.room_name),
                                                'new_room_name': 'Po zmianie', 'in_group': str(self.group.group_id)})
        self.assertRedirects(resp, f"{reverse('my')}?group={self.group.group_id}", fetch_redirect_response=False)

    def test_group_view_form_carries_group(self):
        html = self.client.get(reverse('my') + f'?group={self.group.group_id}').content.decode()
        self.assertIn(f'name="in_group" value="{self.group.group_id}"', html)
        self.assertIn('Nowa tablica w grupie 1A', html)


class GroupMessagesAndArchiveTests(TestCase):
    def setUp(self):
        self.teacher = CustomUser.objects.create_user('n2', password='x', is_creator=True)
        self.student = CustomUser.objects.create_user('u2', password='x')
        self.group = BoardGroups.objects.create(class_name='3C', class_year=2026, owner=self.teacher)
        self.group.users.add(self.student)

    def message_texts(self, resp):
        return [str(m) for m in resp.context['messages']]

    def test_missing_join_code_shows_text_not_level(self):
        self.client.force_login(self.student)
        resp = self.client.post(reverse('shared_board_groups'), {'join_code': ''}, follow=True)
        self.assertEqual(self.message_texts(resp), ['Nie podano kodu dołączeniowego.'])

    def test_missing_group_data_shows_text_not_level(self):
        self.client.force_login(self.teacher)
        resp = self.client.post(reverse('my_board_groups'),
                                {'_method': 'PUT', 'group_id': str(self.group.group_id)}, follow=True)
        self.assertEqual(self.message_texts(resp), ['Nie podano wszystkich danych.'])

    def test_archived_group_is_hidden_from_student(self):
        self.group.archive()
        self.client.force_login(self.student)
        resp = self.client.get(reverse('shared_board_groups'))
        self.assertNotIn(self.group, list(resp.context['groups']))

    def test_cannot_join_archived_group(self):
        self.group.archive()
        other = CustomUser.objects.create_user('u3', password='x')
        self.client.force_login(other)
        self.client.post(reverse('shared_board_groups'), {'join_code': self.group.code})
        self.assertFalse(self.group.users.filter(pk=other.pk).exists())
