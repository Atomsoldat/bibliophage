## Why

The web UI edits documents in floating, draggable windows (`stores/editorWindows.ts`, `TextEditorWindow.vue` + `useDraggable`, `GlobalEditorWindows.vue` rendered as a `pointer-events: none` overlay in `App.vue`). Opening several documents cascades overlapping windows that must be dragged, minimized, and z-index-juggled by hand, and the only way to reach a document not yet open is to leave whatever view is current and go to the Library page. There is no single always-visible place that shows which documents are open or lets you pick the next one while editing. This is friction on the core workflow (browsing and editing multiple documents), and it grows worse the more documents are open at once.

## What Changes

- Replace the floating-window editor shell with a **docked two-pane workspace**: a Library document picker on one side and an editor area on the other, both visible at once (VSCodium-style), reachable as a dedicated workspace surface.
- Replace z-index window stacking with a **tab strip**: one row of open documents, click a tab to make it active, one editor pane shows the active tab, close a tab with `×`, a dirty indicator (`●`) marks tabs with unsaved edits.
- Clicking a row in the docked Library picker **opens that document as a tab** (or focuses the existing tab if already open) — no navigating away.
- **Closing a tab with unsaved changes prompts for confirmation** before discarding (replaces the current `TODO: Add confirmation dialog` no-op discard in `GlobalEditorWindows.vue`).
- **BREAKING (internal store API)**: `editorWindows` store is reshaped to a tabs model — `x`, `y`, `zIndex`, `isMinimized`, cascade positioning, and `useDraggable` are removed; `activeTabId`, tab ordering, and per-tab dirty state are added. No persisted data is affected (prototyping stage, store is in-memory).
- The CodeMirror editor widget and chunk-boundary overlays (`TextEditor.vue`) are **not** touched; they render unchanged inside the active tab's pane.

## Capabilities

### New Capabilities
- `editor-workspace`: how open documents are presented and navigated in the web UI — a docked editor area with a tab strip over an in-memory set of open documents, an always-visible document picker for opening/focusing documents, an active-tab model (exactly one active at a time), and unsaved-change protection when closing a tab.

### Modified Capabilities
<!-- none: no existing capability governs editor presentation; document-classification / document-authority are unaffected -->

## Impact

- **Frontend store**: `stores/editorWindows.ts` reshaped (or renamed to `stores/editorTabs.ts`) — drop window geometry/minimize fields, add `activeTabId`, tab order, and `isDirty` per tab; `openWindow` becomes open-or-focus-tab.
- **Frontend components**: new `EditorWorkspace.vue` (two-pane layout host) and `EditorTabStrip.vue`; `TextEditorWindow.vue` loses `useDraggable`/geometry and becomes the active-tab pane; `GlobalEditorWindows.vue` reworked or replaced; `App.vue` layout changes so the workspace is a real pane beside `router-view`, not a `pointer-events: none` overlay; `Library.vue` / `DocumentTable.vue` reused as the docked picker (open-as-tab wiring).
- **Unsaved-change flow**: confirmation dialog added to the tab-close path.
- **Untouched**: `TextEditor.vue` (CM6 + chunk overlays), the embedding/chunk pipeline, all backend/proto/Python code.
- **Out of scope (deferred to later changes)**: split panes (side-by-side editors), a `Ctrl-P` quick-open command palette, and persistence of open tabs/layout across reloads.
