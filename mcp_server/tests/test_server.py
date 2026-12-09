"""
Testy serwera MCP z zamockowanym API INFOBoard.

Uruchomienie: ``cd mcp_server && pip install -r requirements-dev.txt && pytest``
"""
import asyncio
import base64
import json
import os

os.environ.setdefault('INFOBOARD_API_URL', 'http://infoboard.test/api/agent')
os.environ.setdefault('INFOBOARD_PUBLIC_URL', 'http://testserver')

import httpx2  # noqa: E402
import pytest  # noqa: E402

from mcp.server.auth.middleware.auth_context import auth_context_var  # noqa: E402
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser  # noqa: E402
from mcp.server.auth.provider import AccessToken  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

import server  # noqa: E402

TOKEN = 'ib_abcdefgh_sekret'


class FakeInfoBoard:
    """Udaje API agentow: zapamietuje zadania i zwraca przygotowane odpowiedzi."""

    def __init__(self):
        self.requests = []
        self.responses = {}

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.headers.get('authorization') != f'Bearer {TOKEN}':
            return httpx2.Response(401, json={'detail': 'Unauthorized'})
        key = (request.method, request.url.path)
        status, body = self.responses.get(key, (200, {'ok': True}))
        return httpx2.Response(status, json=body)


@pytest.fixture
def infoboard():
    fake = FakeInfoBoard()
    fake.responses[('GET', '/api/agent/me')] = (200, {'id': 'u1', 'username': 'nauczyciel'})
    server._transport = httpx2.MockTransport(fake.handler)
    server.mcp._token_verifier._cache.clear()
    yield fake
    server._transport = None


def as_user(token=TOKEN):
    return auth_context_var.set(AuthenticatedUser(AccessToken(token=token, client_id='infoboard', scopes=[])))


def run(coro):
    return asyncio.run(coro)


def test_tool_list_contains_board_and_group_tools():
    names = {t.name for t in run(server.mcp.list_tools())}
    expected = {'list_boards', 'create_board', 'read_board', 'view_board', 'add_elements', 'delete_elements', 'list_groups',
                'get_group', 'list_archived_groups', 'assign_board_to_group', 'get_join_code', 'set_drawers'}
    assert expected <= names
    assert not any('delete_board' in n or 'delete_group' in n for n in names)


def test_tools_have_polish_descriptions_and_schemas():
    for tool in run(server.mcp.list_tools()):
        assert tool.description and len(tool.description) > 20, tool.name
        assert tool.input_schema['type'] == 'object'


def test_token_is_forwarded_to_api(infoboard):
    infoboard.responses[('GET', '/api/agent/boards/b1')] = (200, {'id': 'b1', 'elements': []})

    async def call():
        reset = as_user()
        try:
            return await server.mcp.call_tool('read_board', {'board_id': 'b1'})
        finally:
            auth_context_var.reset(reset)

    result = run(call())
    assert infoboard.requests[-1].headers['authorization'] == f'Bearer {TOKEN}'
    assert 'b1' in json.dumps(result.model_dump(mode='json'), ensure_ascii=False)


@pytest.mark.parametrize('status,detail,expected', [
    (403, 'Nie masz prawa rysować na tej tablicy.', 'Nie masz prawa rysować'),
    (404, 'Nie znaleziono tablicy.', 'Nie znaleziono tablicy'),
    (400, 'Element #1: nieznany typ', 'Element #1'),
    (429, 'Za dużo wywołań. Spróbuj ponownie za 12 s.', 'Poczekaj chwilę'),
])
def test_api_errors_become_readable_tool_errors(infoboard, status, detail, expected):
    infoboard.responses[('POST', '/api/agent/boards/b1/elements')] = (status, {'detail': detail})

    async def call():
        reset = as_user()
        try:
            await server.mcp.call_tool('add_elements', {'board_id': 'b1', 'elements': [
                {'type': 'text', 'x': 0, 'y': 0, 'text': 'hej'}]})
        finally:
            auth_context_var.reset(reset)

    with pytest.raises(ToolError, match=expected):
        run(call())


PNG_BYTES = b'\x89PNG\r\n\x1a\nfake'


def test_view_board_returns_image_block(infoboard):
    infoboard.responses[('GET', '/api/agent/boards/b1/image')] = (
        200, {'id': 'b1', 'mimeType': 'image/png', 'data': base64.b64encode(PNG_BYTES).decode()})

    async def call():
        reset = as_user()
        try:
            return await server.mcp.call_tool('view_board', {'board_id': 'b1'})
        finally:
            auth_context_var.reset(reset)

    result = run(call())
    blocks = result.model_dump(mode='json')['content']
    assert [b['type'] for b in blocks] == ['image']
    assert blocks[0]['mime_type'] == 'image/png'
    assert base64.b64decode(blocks[0]['data']) == PNG_BYTES


def test_view_board_rejects_broken_image(infoboard):
    infoboard.responses[('GET', '/api/agent/boards/b1/image')] = (200, {'data': 'to nie jest base64!'})

    async def call():
        reset = as_user()
        try:
            await server.mcp.call_tool('view_board', {'board_id': 'b1'})
        finally:
            auth_context_var.reset(reset)

    with pytest.raises(ToolError, match='nieprawidłowy obraz'):
        run(call())


def test_add_elements_sends_from_alias(infoboard):
    async def call():
        reset = as_user()
        try:
            await server.mcp.call_tool('add_elements', {'board_id': 'b1', 'elements': [
                {'type': 'rectangle', 'x': 0, 'y': 0, 'width': 10, 'height': 10, 'ref': 'a'},
                {'type': 'arrow', 'from': 'a', 'to': 'xyz'}]})
        finally:
            auth_context_var.reset(reset)

    run(call())
    sent = json.loads(infoboard.requests[-1].content)['elements']
    assert sent[1] == {'type': 'arrow', 'from': 'a', 'to': 'xyz'}


def test_revoked_token_gives_clear_message(infoboard):
    async def call():
        reset = as_user('ib_uniewazniony_token')
        try:
            await server.mcp.call_tool('list_groups', {})
        finally:
            auth_context_var.reset(reset)

    with pytest.raises(ToolError, match='unieważniony'):
        run(call())


def test_verifier_accepts_valid_and_rejects_invalid(infoboard):
    verifier = server.mcp._token_verifier
    assert run(verifier.verify_token(TOKEN)).subject == 'u1'
    assert run(verifier.verify_token('ib_zly')) is None


def test_http_endpoint_requires_token(infoboard):
    async def call():
        transport = httpx2.ASGITransport(app=server.app)
        async with httpx2.AsyncClient(transport=transport, base_url='http://testserver') as client:
            return await client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                                     headers={'Accept': 'application/json, text/event-stream'})

    response = run(call())
    assert response.status_code == 401
    assert 'list_boards' not in response.text


def test_http_tools_list_with_token(infoboard):
    async def call():
        transport = httpx2.ASGITransport(app=server.app)
        async with server.app.router.lifespan_context(server.app):
            async with httpx2.AsyncClient(transport=transport, base_url='http://testserver') as client:
                headers = {'Accept': 'application/json, text/event-stream', 'Authorization': f'Bearer {TOKEN}'}
                init = await client.post('/mcp', headers=headers, json={
                    'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                    'params': {'protocolVersion': '2025-06-18', 'capabilities': {},
                               'clientInfo': {'name': 'test', 'version': '1'}}})
                listed = await client.post('/mcp', headers=headers,
                                           json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
                return init, listed

    init, listed = run(call())
    assert init.status_code == 200, init.text
    assert listed.status_code == 200, listed.text
    assert 'add_elements' in listed.text
