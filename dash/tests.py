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


class IntegrationsViewTests(TestCase):
    def setUp(self):
        from agents.models import AgentToken
        self.AgentToken = AgentToken
        self.user = CustomUser.objects.create_user('n', password='x', is_creator=True)
        self.other = CustomUser.objects.create_user('o', password='x')
        self.client.force_login(self.user)

    def test_page_renders_for_teacher_and_student(self):
        self.assertEqual(self.client.get(reverse('integrations')).status_code, 200)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('integrations')).status_code, 200)

    def test_create_shows_token_once(self):
        resp = self.client.post(reverse('integrations'), {'name': 'Claude'})
        html = resp.content.decode()
        token = self.AgentToken.objects.get(user=self.user)
        self.assertIn('ib_' + token.prefix + '_', html)
        self.assertIn('claude mcp add --transport http infoboard', html)
        # po odswiezeniu pelnego tokenu juz nie ma
        again = self.client.get(reverse('integrations')).content.decode()
        self.assertNotIn('ib_' + token.prefix + '_', again)
        self.assertIn(token.display_prefix, again)

    def test_revoke_own_token_stops_it(self):
        token, raw = self.AgentToken.issue(self.user, 'Claude')
        self.client.post(reverse('integrations'), {'_method': 'REVOKE', 'token_id': token.pk})
        self.assertIsNone(self.AgentToken.authenticate(raw))

    def test_cannot_revoke_someone_elses_token(self):
        token, raw = self.AgentToken.issue(self.other, 'Cudzy')
        self.client.post(reverse('integrations'), {'_method': 'REVOKE', 'token_id': token.pk})
        self.assertIsNotNone(self.AgentToken.authenticate(raw))

    def test_limit_message(self):
        for i in range(self.AgentToken.MAX_ACTIVE_PER_USER):
            self.AgentToken.issue(self.user, f't{i}')
        resp = self.client.post(reverse('integrations'), {'name': 'za duzo'}, follow=True)
        self.assertIn('maksymalną liczbę tokenów', resp.content.decode())
