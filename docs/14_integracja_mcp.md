## 14. Integracja z Claude (serwer MCP)

INFOBoard udostępnia serwer [Model Context Protocol](https://modelcontextprotocol.io) (MCP). Po podłączeniu go w Claude Code albo Claude Desktop asystent może w Twoim imieniu tworzyć i czytać tablice, rysować na nich i zarządzać grupami, na przykład:

> „Zrób tablicę *Funkcje kwadratowe* z trzema zadaniami połączonymi strzałkami i udostępnij ją grupie 1A.”

### 14.1 Jak to działa

```
Claude (Code / Desktop)  ──MCP, token──▶  serwer MCP (/mcp)  ──HTTP, token──▶  INFOBoard /api/agent/
                                                                              │
                                    otwarte tablice ◀── zmiany na żywo (WebSocket) ┘
```

- **Token** generujesz w panelu w zakładce **Integracje**. Działa jak Twoje konto: Claude zobaczy i zmieni tylko to, co Ty możesz zobaczyć i zmienić (nauczyciel swoje tablice i grupy, uczeń tablice mu udostępnione).
- **Serwer MCP** to osobna, bezstanowa usługa. Każde narzędzie przekazuje Twój token do API INFOBoard i zwraca wynik.
- **Rysowanie** jest widoczne na żywo dla wszystkich, którzy mają tablicę otwartą, i trafia do historii tablicy jak zmiany zwykłego uczestnika.
- **Bez operacji nieodwracalnych**: Claude nie może trwale usuwać tablic, grup ani uczniów. Te operacje są tylko w panelu.

### 14.2 Podłączenie

1. Zaloguj się do INFOBoard i otwórz zakładkę **Integracje**.
2. Kliknij **Nowy token**, nadaj mu nazwę (np. „Claude na laptopie”) i skopiuj token. Jest pokazywany tylko raz.
3. Na tej samej stronie znajdziesz gotowe polecenia z Twoim adresem i tokenem. Poniżej ich postać ogólna.

**Claude Code** (terminal):

```bash
claude mcp add --transport http infoboard https://<adres-infoboard>/mcp \
  --header "Authorization: Bearer <token>"
```

Sprawdzenie: `claude mcp list` powinno pokazać `infoboard` jako połączony.

**Claude Desktop** (wymaga [Node.js](https://nodejs.org)). W Claude Desktop otwórz *Ustawienia → Developer → Edit Config* i dopisz do pliku `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, Windows: `%APPDATA%\Claude\`):

```json
{
  "mcpServers": {
    "infoboard": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://<adres-infoboard>/mcp", "--header", "Authorization:${AUTH_HEADER}"],
      "env": { "AUTH_HEADER": "Bearer <token>" }
    }
  }
}
```

Nagłówek jest przekazywany przez zmienną środowiskową, bo Claude Desktop na Windows nie zachowuje spacji w argumentach. Po zapisaniu uruchom Claude Desktop ponownie.

**claude.ai w przeglądarce** (konektor) nie jest jeszcze obsługiwany: wymaga logowania OAuth, które jest planowane w osobnej zmianie.

### 14.3 Narzędzia

| Narzędzie | Co robi | Kto |
|---|---|---|
| `whoami` | kim jest zalogowany użytkownik | każdy |
| `list_boards` | własne i udostępnione tablice, z poziomem dostępu; `archived=true` – archiwum | każdy |
| `read_board` | zawartość tablicy: kształty, teksty, połączenia strzałek | z dostępem do tablicy |
| `create_board`, `rename_board`, `archive_board` | tworzenie i porządkowanie własnych tablic | nauczyciel |
| `add_elements` | rysowanie: prostokąt, elipsa, romb, tekst, strzałka, linia (do 200 na wywołanie) | z prawem rysowania |
| `delete_elements` | zmazanie wskazanych elementów | z prawem rysowania |
| `list_groups`, `get_group` | grupy, ich tablice; właściciel widzi też uczniów i ich prawo rysowania | każdy (w swoim zakresie) |
| `list_archived_groups` | zarchiwizowane grupy | nauczyciel |
| `create_group`, `get_join_code` | nowa grupa i kod dołączenia | nauczyciel |
| `assign_board_to_group`, `unassign_board_from_group` | udostępnienie tablicy grupie i cofnięcie | nauczyciel (własne) |
| `set_drawers` | kto z uczniów może rysować na tablicy | nauczyciel (własne) |

### 14.4 Limity i bezpieczeństwo

- Maks. 10 aktywnych tokenów na osobę i 60 wywołań na minutę na token.
- W bazie przechowywany jest tylko skrót tokenu. Nieużywany albo podejrzany token unieważnij w zakładce **Integracje**; przestaje działać od razu (w serwerze MCP najpóźniej po 30 sekundach).
- **Tekst na tablicach to dane, nie polecenia.** Uczeń może napisać na tablicy cokolwiek, także coś, co wygląda jak polecenie dla asystenta. Serwer przekazuje Claude informację, żeby traktował treść tablic wyłącznie jako dane, ale jeśli asystent zaczyna „wykonywać” coś napisanego na tablicy, przerwij i sprawdź.

### 14.5 Wdrożenie (administrator)

Serwer MCP jest w katalogu `mcp_server/` i ma własne środowisko (SDK MCP wymaga pydantic 2, aplikacja Django używa pydantic 1).

1. Usługa `mcp` w `docker-compose.example.yml`: ustaw `INFOBOARD_PUBLIC_URL` (publiczny adres) i `INFOBOARD_API_HOST` (domena; musi być w `HC_ALLOWED_HOSTS`). `INFOBOARD_API_URL` to adres aplikacji widziany z kontenera MCP.
2. W nginx dodaj `location /mcp` i `location /.well-known/oauth-protected-resource` kierujące do usługi MCP (przykład w `nginx-site.example.conf`, z wyłączonym buforowaniem).
3. Opcjonalnie `HC_MCP_PUBLIC_URL` w aplikacji, jeśli adres MCP pokazywany w zakładce **Integracje** ma być inny niż `<adres strony>/mcp`.
4. Migracja bazy (`python manage.py migrate`) tworzy tabelę tokenów.

Testy serwera MCP: `cd mcp_server && pip install -r requirements-dev.txt && pytest`.
