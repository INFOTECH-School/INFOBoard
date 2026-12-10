import uuid
from datetime import datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login as auth_login
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Count
from django.http import JsonResponse
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.shortcuts import render, redirect, get_object_or_404
from django.views import View

from agents.models import AgentToken, TokenLimitExceeded
from collab.models import ExcalidrawRoom, BoardGroups, CustomUser
from collab.utils import get_or_create_room
from draw.utils import validate_room_name
from draw.utils.auth import require_group_owner, is_creator_or_in_staff, owner_required


def login(request):
    if request.user.is_authenticated:
        return redirect(home_url_for(request.user))
    # Pobierz parametr 'next' z GET; jeśli jest pusty, użyj domyślnego URL-a.
    next_url = request.GET.get('next')
    # 'next' tylko w obrebie tej strony (bez przekierowan na obce domeny)
    if not next_url or not url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        next_url = None

    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user is not None:
            auth_login(request, user)
            messages.success(request, 'Pomyślnie zalogowano!')
            return redirect(next_url or home_url_for(user))
        else:
            messages.add_message(request, 35, 'Nieprawidłowa nazwa lub hasło', 'danger')

    return render(request, 'login.html', {'next': next_url or ''})


def home_url_for(user):
    """Strona startowa po zalogowaniu: grupy (nauczyciel - swoje, uczen - wspolne)."""
    if user.is_authenticated and (user.is_creator or user.is_staff or user.is_superuser):
        return reverse('my_board_groups')
    return reverse('shared_board_groups')


def redirect_to_my(request):
    if not request.user.is_authenticated:
        return redirect('custom_login')
    return redirect(home_url_for(request.user))

@method_decorator(is_creator_or_in_staff, name='dispatch')
class MyBoardView(View):
    template_name = 'my_whiteboards.html'

    def get(self, request):
        tables = ExcalidrawRoom.objects.filter(room_created_by=request.user, archived_at__isnull=True)

        # opcjonalny filtr ?group=<uuid> - tylko tablice z jednej z wlasnych grup
        selected_group = None
        group_param = request.GET.get('group')
        if group_param:
            try:
                group_id = uuid.UUID(group_param)
            except ValueError:
                group_id = None
            selected_group = BoardGroups.objects.filter(
                group_id=group_id, owner=request.user, archived_at__isnull=True).first() if group_id else None
            if selected_group is None:
                messages.add_message(request, 35, _("Nie znaleziono grupy o podanym ID."), 'danger')
                return redirect('my_board_groups')
            tables = tables.filter(boards=selected_group)

        tables = list(tables.distinct().prefetch_related('boards', 'users_that_can_draw').order_by('-last_update'))
        groups = BoardGroups.objects.filter(owner=request.user).prefetch_related('users')

        # osoby, ktorym mozna dac uprawnienie do rysowania: uczniowie z grup nauczyciela
        # oraz osoby, ktore juz maja uprawnienie na ktorejs tablicy
        candidates = {}
        for group in groups:
            for user in group.users.all():
                candidates[user.pk] = user
        for board in tables:
            # ID grup i osob rysujacych dla danej tablicy - okna dialogowe zaznaczaja je per tablica
            board.group_ids = ",".join(str(group.group_id) for group in board.boards.all())
            drawers = list(board.users_that_can_draw.all())
            board.drawer_ids = ",".join(str(user.pk) for user in drawers)
            for user in drawers:
                candidates[user.pk] = user
        draw_candidates = sorted(
            candidates.values(), key=lambda u: ((u.get_full_name() or u.username).lower(), u.username))

        return render(request, self.template_name, {
            'tables': tables, 'groups': groups, 'draw_candidates': draw_candidates,
            'selected_group': selected_group})

    def post(self, request):
        if request.POST.get('_method') == 'DELETE':
            return self.delete(request)

        if request.POST.get('_method') == 'PUT':
            return self.put(request)

        if request.POST.get('_method') == 'PATCH':
            return self.patch(request)

        if request.POST.get('_method') == 'ARCHIVE':
            return self.archive(request)

        room_name = request.POST.get('room_name')
        if not room_name:
            messages.error(request, _("Nie podano nazwy tablicy."))
            return redirect(self.back(request))

        # Create the board; get_or_create returns a tuple (instance, created)
        room, created = ExcalidrawRoom.objects.get_or_create(
            user_room_name=room_name,
            room_created_by=request.user
        )
        if not created:
            messages.error(request, _("Nazwa tablicy została już użyta!"))
            return redirect(self.back(request))

        # tablica tworzona w widoku grupy trafia od razu do tej grupy
        group = self.current_group(request)
        if group is not None:
            group.boards.add(room)
            messages.success(request, _('Utworzono tablicę w grupie %(group)s.') % {
                'group': f'{group.class_name} {group.class_year}'})
        else:
            messages.success(request, _('Pomyślnie utworzono tablicę!'))
        return redirect(self.back(request))

    @staticmethod
    def current_group(request):
        """Wlasna, niezarchiwizowana grupa z pola ``in_group`` formularza (widok tablic grupy)."""
        try:
            group_id = uuid.UUID(request.POST.get('in_group') or '')
        except ValueError:
            return None
        return BoardGroups.objects.filter(
            group_id=group_id, owner=request.user, archived_at__isnull=True).first()

    def back(self, request):
        """Powrot do listy tablic - do widoku grupy, jesli akcja byla wykonana w nim."""
        group = self.current_group(request)
        return f"{reverse('my')}?group={group.group_id}" if group else reverse('my')

    def delete(self, request):
        room_name = request.POST.get('room_name')
        if not room_name:
            messages.error(request, _("Nie podano nazwy tablicy."))
            return redirect(self.back(request))

        try:
            room = ExcalidrawRoom.objects.get(room_name=room_name, room_created_by=request.user)
        except ExcalidrawRoom.DoesNotExist:
            messages.error(request, _("Nie znaleziono tablicy o podanej nazwie."))
            return redirect(self.back(request))

        room.delete()
        messages.success(request, _("Pomyślnie usunięto tablicę!"))
        return redirect(self.back(request))

    def archive(self, request):
        room_name = request.POST.get('room_name')
        if not room_name:
            messages.error(request, _("Nie podano nazwy tablicy."))
            return redirect(self.back(request))

        try:
            room = ExcalidrawRoom.objects.get(room_name=room_name, room_created_by=request.user)
        except ExcalidrawRoom.DoesNotExist:
            messages.error(request, _("Nie znaleziono tablicy o podanej nazwie."))
            return redirect(self.back(request))

        room.archive()
        messages.success(request, _("Tablica została zarchiwizowana."))
        return redirect(self.back(request))

    def put(self, request):
        room_name = request.POST.get('room_name')
        new_room_name = request.POST.get('new_room_name')

        if not room_name or not new_room_name:
            messages.error(request, _("Nie podano nazwy tablicy."))
            return redirect(self.back(request))

        try:
            room = ExcalidrawRoom.objects.get(room_name=room_name, room_created_by=request.user)
        except ExcalidrawRoom.DoesNotExist:
            messages.error(request, _("Nie znaleziono tablicy o podanej nazwie."))
            return redirect(self.back(request))

        room.user_room_name = new_room_name
        room.save()
        messages.success(request, _("Pomyślnie zmieniono nazwę tablicy!"))
        return redirect(self.back(request))

    def patch(self, request):
        try:
            checked_users = CustomUser.objects.filter(pk__in=request.POST.getlist('users'))
            board_id = request.POST.get('board_id')
            # tylko wlasciciel tablicy moze zmieniac uprawnienia do rysowania
            board = get_object_or_404(ExcalidrawRoom, room_name=board_id, room_created_by=request.user)
            board.users_that_can_draw.set(checked_users)
            board.save()
            messages.success(request, _("Pomyślnie przypisano uprawnienia do pisania!"))
            return redirect(self.back(request))
        except Exception as e:
            messages.warning(request, _(f"Wystąpił błąd przy przypisywaniu uprawnień. Błąd: {e}"))
            return redirect(self.back(request))
@login_required
def shared_board(request):
    accessible_boards = ExcalidrawRoom.objects.filter(
        Q(boards__users=request.user), archived_at__isnull=True
    )

    # Opcjonalny filtr ?group=<uuid> - pokazuje tylko tablice z wybranej grupy
    selected_group = None
    group_param = request.GET.get('group')
    if group_param:
        try:
            group_id = uuid.UUID(group_param)
        except ValueError:
            messages.add_message(request, 35, _("Nieprawidłowy identyfikator grupy."), 'danger')
            return redirect('shared_board_groups')

        selected_group = BoardGroups.objects.filter(
            group_id=group_id, users=request.user, archived_at__isnull=True).first()
        if selected_group is None:
            messages.add_message(request, 35, _("Nie znaleziono grupy o podanym ID."), 'danger')
            return redirect('shared_board_groups')

        accessible_boards = accessible_boards.filter(boards=selected_group)

    accessible_boards = accessible_boards.distinct().select_related(
        'room_created_by').prefetch_related('boards').order_by('last_update')

    # jedno zapytanie zamiast sprawdzania uprawnień osobno dla każdej tablicy
    drawable_ids = set(
        request.user.drawing_users_in_table.values_list('room_name', flat=True))
    formatted_borads = [
        {
            'board': board,
            'can_user_draw': board.room_name in drawable_ids
        }
        for board in accessible_boards
    ]
    return render(request, 'shered_whiteboards.html', {
        'tables': formatted_borads,
        'selected_group': selected_group,
    })


@method_decorator(is_creator_or_in_staff, name='dispatch')
class ArchivedBoardView(View):
    template_name = 'archived_whiteboards.html'

    def get(self, request):
        tables = ExcalidrawRoom.objects.filter(
            room_created_by=request.user, archived_at__isnull=False).all().order_by('-archived_at')
        return render(request, self.template_name, {'tables': tables})

    def post(self, request):
        if request.POST.get('_method') == 'DELETE':
            return self.delete(request)
        return self.restore(request)

    def _get_room(self, request):
        room_name = request.POST.get('room_name')
        if not room_name:
            messages.error(request, _("Nie podano nazwy tablicy."))
            return None
        try:
            return ExcalidrawRoom.objects.get(room_name=room_name, room_created_by=request.user)
        except ExcalidrawRoom.DoesNotExist:
            messages.error(request, _("Nie znaleziono tablicy o podanej nazwie."))
            return None

    def restore(self, request):
        room = self._get_room(request)
        if room is None:
            return redirect('archived')
        room.restore()
        messages.success(request, _("Tablica została przywrócona."))
        return redirect('archived')

    def delete(self, request):
        room = self._get_room(request)
        if room is None:
            return redirect('archived')
        room.delete()
        messages.success(request, _("Pomyślnie usunięto tablicę!"))
        return redirect('archived')


@method_decorator(is_creator_or_in_staff, name='dispatch')
class MyBoardGroup(View):
    template_name = 'boards_group.html'

    def get(self, request):
        # Get all non-archived groups owned by the user and annotate with the count of boards
        groups = BoardGroups.objects.filter(
            owner=request.user, archived_at__isnull=True).annotate(board_count=Count('boards')).all()

        # Annotate each group with the comma-separated list of board IDs (for modal checkbox checking)
        for group in groups:
            group.board_ids = ",".join(str(board.room_name) for board in group.boards.all())

        # Get all non-archived boards created by the user
        boards = ExcalidrawRoom.objects.filter(
            room_created_by=request.user, archived_at__isnull=True).all()

        return render(request, self.template_name, {'groups': groups, 'boards': boards})


    def post(self, request):

        if request.POST.get('_method') == 'DELETE':
            return self.delete(request)

        if request.POST.get('_method') == 'PUT':
            return self.put(request)

        if request.POST.get('_method') == 'ARCHIVE':
            return self.archive(request)

        class_name = request.POST.get('class_name')
        if not class_name:
            messages.error(request, _("Nie podano nazwy grupy."))
            return redirect('my_board_groups')

        class_year = request.POST.get('class_year')
        if not class_year:
            messages.error(request, _("Nie podano roku klasy."))
            return redirect('my_board_groups')

        category = request.POST.get('category')
        if not category:
            messages.error(request, _("Nie podano kategorii."))
            return redirect('my_board_groups')

        # Create the group; join code will be generated automatically
        BoardGroups.objects.create(
            class_name=class_name,
            class_year=class_year,
            category=category,
            owner=request.user
        )
        messages.success(request, _("Pomyślnie utworzono grupę!"))
        return redirect('my_board_groups')

    @method_decorator(require_group_owner)
    def delete(self, request):
        group_id = request.POST.get('group_id')
        if not group_id:
            messages.error(request, _("Nie podano ID grupy."))
            return redirect('my_board_groups')

        try:
            group = BoardGroups.objects.get(group_id=group_id, owner=request.user)
        except BoardGroups.DoesNotExist:
            messages.add_message(request, 35, _("Nie znaleziono grupy o podanym ID."), 'danger')
            return redirect('my_board_groups')

        group.delete()
        messages.success(request, _("Pomyślnie usunięto grupę!"))
        return redirect('my_board_groups')

    @method_decorator(require_group_owner)
    def archive(self, request):
        group_id = request.POST.get('group_id')
        if not group_id:
            messages.error(request, _("Nie podano ID grupy."))
            return redirect('my_board_groups')

        try:
            group = BoardGroups.objects.get(group_id=group_id, owner=request.user)
        except BoardGroups.DoesNotExist:
            messages.add_message(request, 35, _("Nie znaleziono grupy o podanym ID."), 'danger')
            return redirect('my_board_groups')

        group.archive()
        messages.success(request, _("Grupa i jej tablice zostały zarchiwizowane."))
        return redirect('my_board_groups')

    @method_decorator(require_group_owner)
    def put(self, request):
        group_id = request.POST.get('group_id')
        new_class_name = request.POST.get('class_name')
        new_class_year = request.POST.get('class_year')
        new_category = request.POST.get('category')

        if not group_id or not new_class_name or not new_class_year or not new_category:
            messages.error(request, _("Nie podano wszystkich danych."), 'danger')
            return redirect('my_board_groups')

        try:
            group = BoardGroups.objects.get(group_id=group_id, owner=request.user)
        except BoardGroups.DoesNotExist:
            messages.add_message(request, 35, _("Nie znaleziono grupy o podanym ID."), 'danger')
            return redirect('my_board_groups')

        group.class_name = new_class_name
        group.class_year = new_class_year
        group.category = new_category
        group.save()

        messages.success(request, _("Pomyślnie zmieniono dane grupy!"))
        return redirect('my_board_groups')


@method_decorator(is_creator_or_in_staff, name='dispatch')
class ArchivedBoardGroup(View):
    template_name = 'archived_boards_group.html'

    def get(self, request):
        groups = BoardGroups.objects.filter(
            owner=request.user, archived_at__isnull=False
        ).annotate(board_count=Count('boards')).all().order_by('-archived_at')
        return render(request, self.template_name, {'groups': groups})

    def post(self, request):
        if request.POST.get('_method') == 'DELETE':
            return self.delete(request)
        return self.restore(request)

    def _get_group(self, request):
        group_id = request.POST.get('group_id')
        if not group_id:
            messages.error(request, _("Nie podano ID grupy."))
            return None
        try:
            return BoardGroups.objects.get(group_id=group_id, owner=request.user)
        except BoardGroups.DoesNotExist:
            messages.add_message(request, 35, _("Nie znaleziono grupy o podanym ID."), 'danger')
            return None

    @method_decorator(require_group_owner)
    def restore(self, request):
        group = self._get_group(request)
        if group is None:
            return redirect('archived_groups')
        group.restore()
        messages.success(request, _("Grupa i jej tablice zostały przywrócone."))
        return redirect('archived_groups')

    @method_decorator(require_group_owner)
    def delete(self, request):
        group = self._get_group(request)
        if group is None:
            return redirect('archived_groups')
        group.delete()
        messages.success(request, _("Pomyślnie usunięto grupę!"))
        return redirect('archived_groups')


@method_decorator(login_required, name='dispatch')
class SharedBoardGroup(View):
    template_name = 'shared_boards_group.html'

    def get(self, request):
        groups = (BoardGroups.objects
                  .filter(users=request.user, archived_at__isnull=True)
                  .annotate(board_count=Count('boards')))
        return render(request, self.template_name, {'groups': groups})

    def post(self, request):

        _method = request.POST.get('_method', '').upper()
        if _method == 'LEAVE':
            return self.leave(request)

        # Process join group form submission
        join_code = request.POST.get('join_code')
        if not join_code:
            messages.error(request, _("Nie podano kodu dołączeniowego."), 'danger')
            return redirect('shared_board_groups')

        # Do zarchiwizowanej grupy nie da sie dolaczyc, traktujemy ja jak nieistniejaca.
        group = BoardGroups.objects.filter(code=join_code, archived_at__isnull=True).first()
        if not group:
            messages.add_message(request, 35, _("Nie znaleziono grupy o podanym kodzie."), 'danger')
            return redirect('shared_board_groups')

        # Prevent the owner from joining their own group
        if group.owner == request.user:
            messages.add_message(request, 35, _("Nie możesz dołączyć do własnej grupy."), 'danger')
            return redirect('shared_board_groups')

        group.users.add(request.user)
        messages.success(request, _("Pomyślnie dołączono do grupy!"))
        return redirect('shared_board_groups')

    def leave(self, request):
        group_id = request.POST.get('group_id')
        if not group_id:
            messages.add_message(request, 35, _("Nie podano ID grupy."), 'danger')
            return redirect('shared_board_groups')

        group = BoardGroups.objects.filter(group_id=group_id).first()
        if not group:
            messages.add_message(request, 35, _("Nie znaleziono grupy o podanym ID."), 'danger')
            return redirect('shared_board_groups')
        # Ensure the owner cannot leave their own group
        if group.owner == request.user:
            messages.add_message(request, 35, _("Nie możesz wypisać się z własnej grupy."), 'danger')
            return redirect('shared_board_groups')

        group.users.remove(request.user)
        messages.success(request, _("Pomyślnie wypisano się z grupy!"))
        return redirect('shared_board_groups')


@is_creator_or_in_staff
def share_board(request):
    if request.method == 'POST':
        board_id = request.POST.get('board_id')
        if not board_id:
            messages.error(request, _("Nie podano identyfikatora tablicy."))
            return redirect('my')

        # Get the board; ensure the current user has permission (e.g. is the owner)
        board = get_object_or_404(ExcalidrawRoom, room_name=board_id, room_created_by=request.user)

        # Get the list of selected group IDs from checkboxes; returns an empty list if none are selected.
        selected_group_ids = request.POST.getlist('groups')

        # Retrieve the corresponding BoardGroups objects owned by the current user.
        groups = BoardGroups.objects.filter(group_id__in=selected_group_ids, owner=request.user)

        # Update the many-to-many relation: set board.boards to exactly these groups.
        board.boards.set(groups)

        messages.success(request, _("Udostępnianie tablicy zostało zaktualizowane."))
        return redirect('my')
    else:
        messages.error(request, _("Nieprawidłowa metoda żądania."))
        return redirect('my')

@is_creator_or_in_staff
@require_group_owner
def manage_group_boards(request):
    if request.method == 'POST':
        group_id = request.POST.get('group_id')
        if not group_id:
            messages.error(request, _("Nie podano ID grupy."))
            return redirect('my_board_groups')

        group = get_object_or_404(BoardGroups, group_id=group_id, owner=request.user)
        selected_board_ids = request.POST.getlist('boards')
        boards = ExcalidrawRoom.objects.filter(room_created_by=request.user, room_name__in=selected_board_ids)
        group.boards.set(boards)  # Update the many-to-many relationship
        messages.success(request, _("Zaktualizowano tablice w grupie."))
        return redirect('my_board_groups')
    else:
        messages.error(request, _("Nieprawidłowa metoda żądania."))
        return redirect('my_board_groups')

@is_creator_or_in_staff
@require_group_owner
def get_group_users(request, group_id):
    group = get_object_or_404(BoardGroups, group_id=group_id, owner=request.user)
    users = group.users.all()

    user_data = [
        {
            'id': user.id,
            'full_name': user.get_full_name(),
            'username': user.username
        }
        for user in users
    ]

    return JsonResponse({'users': user_data})

@is_creator_or_in_staff
@require_group_owner
def manage_group_users(request):
    if request.method == 'POST':
        group_id = request.POST.get('group_id')
        user_ids_to_remove = request.POST.getlist('users')  # List of user IDs to remove

        if not group_id:
            messages.error(request, _("Nie podano ID grupy."))
            return redirect('my_board_groups')

        group = get_object_or_404(BoardGroups, group_id=group_id, owner=request.user)

        # Remove selected users from the group
        users_to_remove = CustomUser.objects.filter(id__in=user_ids_to_remove)
        group.users.remove(*users_to_remove)  # Remove the users from the group

        messages.success(request, _("Użytkownicy zostali usunięci z grupy."))
        return redirect('my_board_groups')
    else:
        messages.error(request, _("Nieprawidłowa metoda żądania."))
        return redirect('my_board_groups')


@method_decorator(login_required, name='dispatch')
class SettingsView(View):
    """
    Ustawienia konta: wyglad (motyw, kolor przewodni - zapisywane w ciasteczkach przez JS)
    oraz integracje z AI (osobiste tokeny API dla serwera MCP).
    """
    template_name = 'settings.html'

    def get(self, request):
        return render(request, self.template_name, {
            'tokens': AgentToken.objects.filter(user=request.user),
            'max_tokens': AgentToken.MAX_ACTIVE_PER_USER,
            'open_token': request.GET.get('token', ''),
        })

    def post(self, request):
        action = request.POST.get('_method', 'CREATE')
        if action in ('RENAME', 'REVOKE'):
            token = AgentToken.objects.filter(pk=request.POST.get('token_id'), user=request.user).first()
            if token is None:
                messages.add_message(request, 35, _("Nie znaleziono tokenu."), 'danger')
            elif action == 'REVOKE':
                token.revoke()
                messages.success(request, _("Token został unieważniony i usunięty."))
            elif (request.POST.get('name') or '').strip():
                token.rename(request.POST['name'])
                messages.success(request, _("Zmieniono nazwę tokenu."))
            return redirect(reverse('settings') + '#integracje')

        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.add_message(request, 35, _("Podaj nazwę tokenu."), 'danger')
            return redirect(reverse('settings') + '#integracje')
        try:
            token, _raw = AgentToken.issue(request.user, name)
        except TokenLimitExceeded:
            messages.add_message(request, 35, _("Masz już maksymalną liczbę tokenów. Unieważnij nieużywany token."), 'danger')
            return redirect(reverse('settings') + '#integracje')
        # po utworzeniu od razu otwieramy okno tokenu (wartosc pobiera JS z endpointu reveal)
        return redirect(f"{reverse('settings')}?token={token.pk}#integracje")


@login_required
def reveal_token(request, token_id):
    """Pelna wartosc tokenu i gotowe konfiguracje - tylko dla wlasciciela."""
    token = get_object_or_404(AgentToken, pk=token_id, user=request.user)
    raw = token.reveal()
    mcp_url = settings.MCP_PUBLIC_URL or request.build_absolute_uri('/mcp')
    response = JsonResponse({
        'id': token.pk,
        'name': token.name,
        'prefix': token.display_prefix,
        'token': raw,
        'mcp_url': mcp_url,
    })
    response['Cache-Control'] = 'no-store'
    return response


def integrations_redirect(request):
    return redirect(reverse('settings') + '#integracje')
