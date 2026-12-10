![TABLICA](https://github.com/user-attachments/assets/bc54746e-1b9e-4839-b0c1-6716cfbebc46)
# INFOBoard

INTERAKTYWNA APLIKACJA WHITEBOARD Z WSPÓŁPRACĄ RZECZYWISTĄ

Repozytorium INFOBoard to projekt typu "whiteboard" o otwartym kodzie źródłowym, umożliwiający wspólną edycję diagramów i rysunków.

## Spis treści dokumentacji

Dokumentacja techniczna znajduje się w katalogu `docs/`:

1. [Wprowadzenie](docs/01_wprowadzenie.md)
2. [Architektura systemu](docs/02_architektura_systemu.md)
3. [Instalacja i uruchomienie lokalne](docs/03_instalacja_i_uruchomienie_lokalne.md)
4. [Konfiguracja produkcyjna](docs/04_konfiguracja_produkcjna.md)
5. [Baza danych i modele](docs/05_baza_danych_i_modele.md)
6. [API i komunikacja w czasie rzeczywistym](docs/06_api_i_komunikacja_w_czasie_rzeczywistym.md)
7. [Frontend](docs/07_frontend.md)
8. [Dashboard i zarządzanie](docs/08_dashboard_i_zarzadzanie.md)
9. [Aplikacja collab](docs/09_aplikacja_collab.md)
10. [Aplikacja draw](docs/10_aplikacja_draw.md)
11. [Aplikacja devscripts](docs/11_aplikacja_devscripts.md)
12. [CI/CD i zarządzanie wersjami](docs/12_ci_cd_i_zarzadzanie_wersjami.md)
13. [Contributing i licencja](docs/13_contributing_i_licencja.md)
14. [Integracja z Claude (serwer MCP)](docs/14_integracja_mcp.md)

## Szybki start

Zobacz sekcję [Instalacja i uruchomienie lokalne](docs/03_instalacja_i_uruchomienie_lokalne.md) aby uruchomić projekt na swojej maszynie.

## Integracja z Claude (MCP)

INFOBoard ma serwer MCP, dzięki któremu Claude może tworzyć i czytać tablice, rysować na nich na żywo i zarządzać grupami, zawsze w granicach uprawnień użytkownika. Uczniowie mogą przez Claude tylko odczytywać tablice swoich grup.

1. Kliknij swoje konto w lewym dolnym rogu panelu → **Integracje** → **Nowy token**. W oknie tokenu skopiujesz gotowe polecenie (do okna wrócisz, klikając token na liście).
2. Podłącz serwer:
   - **Claude Code:**
     ```bash
     claude mcp add --transport http infoboard https://<adres-infoboard>/mcp --header "Authorization: Bearer <token>"
     ```
   - **Claude Desktop** (wymaga Node.js): dopisz do `claude_desktop_config.json`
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
3. Poproś Claude np.: *„Pokaż moje grupy i zrób dla 1A tablicę z trzema zadaniami o funkcjach kwadratowych.”*

Szczegóły, lista narzędzi, limity i wdrożenie: [docs/14_integracja_mcp.md](docs/14_integracja_mcp.md).

## Wkład w projekt

Zapoznaj się z [zasadami kontrybucji](docs/13_contributing_i_licencja.md#131-contributing-wklad-w-projekt) i licencją.

---

*Dokumentacja generowana automatycznie.*
