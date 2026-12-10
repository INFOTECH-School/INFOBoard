import { AppState, ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types/types"
import { ImportedDataState } from "@excalidraw/excalidraw/types/data/types"
import { RefObject, useCallback, useRef } from "react"

import { BroadcastedExcalidrawElement } from "../types"
import { getJsonScript } from "../utils"
import { loadLibrary } from "./library"

/**
 * Widok tablicy (przesuniecie i zoom), ktory zapamietujemy miedzy wizytami.
 */
type SavedViewport = Pick<AppState, "scrollX" | "scrollY" | "zoom">

const VIEWPORT_KEY_PREFIX = "infoboard:view:"

// Stare wersje zapisywaly caly stan tablicy (elementy + pliki base64) pod kluczem "false"
// (blad: zamiast nazwy pokoju przekazywano flage IS_READONLY_MODE). Ten wpis potrafil miec
// wiele MB i nigdy nie byl odczytywany, wiec go sprzatamy.
const LEGACY_BROKEN_KEY = "false"

function viewportKey(roomName: string) {
  return VIEWPORT_KEY_PREFIX + roomName
}

function loadViewport(roomName: string): Partial<SavedViewport> {
  try {
    const raw = localStorage.getItem(viewportKey(roomName))
    if (!raw) return {}
    const v = JSON.parse(raw)
    if (
      typeof v?.scrollX === "number" &&
      typeof v?.scrollY === "number" &&
      typeof v?.zoom?.value === "number"
    ) {
      return { scrollX: v.scrollX, scrollY: v.scrollY, zoom: { value: v.zoom.value } }
    }
  } catch {
    // uszkodzony wpis - ignorujemy i startujemy od domyslnego widoku
  }
  return {}
}

/**
 * Get initial data for the room. Elements and files come from the server
 * (JSON scripts `#initial-elements` and `#files`); the last viewport of
 * this room is restored from localStorage.
 *
 * @param roomName room name to get initial data for
 * @returns initial data for the room
 */
export function getInitialData(roomName: string): ImportedDataState {
  try {
    localStorage.removeItem(LEGACY_BROKEN_KEY)
  } catch {}

  const elementsFromServer: BroadcastedExcalidrawElement[] = takeJsonScript("initial-elements", [])
  const filesFromServer = takeJsonScript("files", {})

  return {
    elements: elementsFromServer,
    appState: loadViewport(roomName) as ImportedDataState["appState"],
    libraryItems: loadLibrary(),
    files: filesFromServer,
  }
}

/**
 * Reads a JSON script and removes it from the DOM, so the (possibly
 * multi-megabyte) text does not stay in memory for the whole session.
 */
function takeJsonScript(id: string, init: any) {
  const data = getJsonScript(id, init)
  document.getElementById(id)?.remove()
  return data
}

/**
 * @returns initial data for replay mode
 */
export function getInitialReplayData(): ImportedDataState {
  return { files: takeJsonScript("files", {}) }
}

/**
 * A react hook which saves the current viewport (scroll position and zoom)
 * of the room, so the board opens at the same place next time.
 *
 * @param apiRef a ref to the excalidraw API
 * @param roomName room name to save the viewport for
 * @returns callback saving the viewport; optionally takes the current app state
 */
export function useSaveViewport(apiRef: RefObject<ExcalidrawImperativeAPI>, roomName: string) {
  const last = useRef<string>("")
  return useCallback(
    (appState?: AppState) => {
      const s = appState ?? apiRef.current?.getAppState()
      if (!s) return
      const value = JSON.stringify({ scrollX: s.scrollX, scrollY: s.scrollY, zoom: { value: s.zoom.value } })
      if (value === last.current) return
      last.current = value
      try {
        localStorage.setItem(viewportKey(roomName), value)
      } catch {
        // brak miejsca / tryb prywatny - zapamietanie widoku nie jest krytyczne
      }
    },
    [apiRef, roomName]
  )
}
