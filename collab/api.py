from asyncio import gather

from asgiref.sync import sync_to_async
from django.core.exceptions import ValidationError
from django.db.utils import IntegrityError
from django.http import HttpRequest, JsonResponse
from ninja import Router

from draw.utils import async_get_object_or_404
from draw.utils.auth import require_staff_user, owner_required, group_and_login_required

from . import models as m
from .types import ExcalidrawBinaryFile
from .utils import get_or_create_room, get_room_record_ids, require_room_access, room_access_check

collab_router = Router(tags=['collab'])


@collab_router.get(
    '/{room_name}/file/{file_id}.json',
    response=ExcalidrawBinaryFile, url_name="get_file")
@group_and_login_required
async def get_file(request: HttpRequest, room_name: str, file_id: str):
    room_tuple, file_obj = await gather(
        get_or_create_room(room_name=room_name),
        async_get_object_or_404(m.ExcalidrawFile, element_file_id=file_id, belongs_to=room_name))
    room_obj, __ = room_tuple
    return file_obj.to_excalidraw_file_schema()


@collab_router.put('/{room_name}/file/{file_id}.json', url_name="put_file")
@owner_required
async def put_file(request: HttpRequest, room_name: str, file_id: str,
                   content: ExcalidrawBinaryFile):
    try:
        file_obj = m.ExcalidrawFile.from_excalidraw_file_schema(room_name, content)
    except ValidationError as e:
        return JsonResponse({'detail': e.messages}, status=400)
    try:
        await sync_to_async(file_obj.save)()
    except IntegrityError:
        # the file is already there. just act like everything was ok.
        pass
    return {'id': file_id}


@collab_router.get('/{room_name}/index.json', url_name="get_room")
@owner_required
async def get_room(request: HttpRequest, room_name: str):
    room_obj, __ = await get_or_create_room(room_name=room_name)
    return room_obj.elements


@collab_router.get('/{room_name}/records.json', url_name="get_record_ids")
@owner_required
async def get_record_ids(request: HttpRequest, room_name: str):
    return await get_room_record_ids(room_name)


@collab_router.get('/{room_name}/records/{pk}.json', url_name="get_record")
@owner_required
async def get_record(request: HttpRequest, room_name: str, pk: int):
    # wpis musi nalezec do tej tablicy, do ktorej uzytkownik ma dostep
    log_obj = await async_get_object_or_404(m.ExcalidrawLogRecord, pk=pk, room_name=room_name)
    return log_obj.content
