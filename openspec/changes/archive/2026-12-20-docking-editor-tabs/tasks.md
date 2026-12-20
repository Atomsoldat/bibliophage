# Tasks — docking-editor-tabs

Red/green TDD throughout: each implementation task is preceded by a failing-test task. Tests live beside the existing `web-ui/src/**/*.spec.ts` suites and run under `vitest` (invoke as `corepack yarn test` — `yarn` is not on PATH; corepack provides the pinned yarn@4.11.0).

> NOTE (apply, Dec 2026): `vue-tsc -b` has **76 pre-existing errors on master**, unrelated to this change (protobuf-`Tag` structural typing across ChunkEditor, DataTable, MetadataEditModal, TextEditor, TagManager, …). The "type-checks clean" acceptance criterion is therefore recalibrated to **"introduce zero new errors above the 76 baseline"**. Each edited/new file must be clean; the total count must not rise.

## 1. Store: reshape to a tab model

- [x] 1.1 (RED) Extend `stores/editorTabs.spec.ts` (renamed from `editorWindows.spec.ts`): assert the store exposes `tabs`, `activeTabId`, and that opening a document sets it active. Run — fails.
- [x] 1.2 (GREEN) Rename `stores/editorWindows.ts` → `stores/editorTabs.ts`; drop `x`, `y`, `zIndex`, `isMinimized`, `calculatePosition`, cascade offsets, `bringToFront`, `toggleMinimize`, `updatePosition`; add `activeTabId`, `setActiveTab(id)`, and `isDirty` to the tab shape. Run 1.1 — passes.
- [x] 1.3 (RED) Add a test: calling the open function twice with the same `documentId` yields one tab and focuses it (no duplicate); with an empty `documentId` (new blank doc) always yields a new tab. Run — fails.
- [x] 1.4 (GREEN) Implement `openOrFocusTab`: existing non-empty `documentId` → activate and return existing id; otherwise push a new active tab. Run 1.3 — passes.
- [x] 1.5 (RED) Add a test: editing a tab's content sets `isDirty`; `markSaved(id)` clears it; content reverted to the last-saved value leaves `isDirty` false. Run — fails.
- [x] 1.6 (GREEN) Implement dirty tracking (compare live content to last-saved content per tab) and `markSaved`. Run 1.5 — passes.
- [x] 1.7 Update the two open call sites — `Library.vue` (`handleEditDocument`) and `DocumentNewEntryButton.vue` — to use `openOrFocusTab`. Verify: `vue-tsc` type-checks clean.

## 2. Tab strip component

- [x] 2.1 (RED) Add `components/EditorTabStrip.spec.ts`: mounting with N tabs renders N tab elements; clicking a non-active tab emits/sets it active; clicking `×` requests close for that tab; a dirty tab shows the `●` indicator, a clean tab does not. Run — fails.
- [x] 2.2 (GREEN) Implement `components/EditorTabStrip.vue`: renders `store.tabs`, highlights `activeTabId`, click-to-activate, `×` close button per tab, dirty `●` bound to `tab.isDirty`. Run 2.1 — passes.

## 3. Workspace layout (docked two-pane)

- [x] 3.1 (RED) Add `components/EditorWorkspace.spec.ts`: with at least one open tab, both the picker region and the editor region are present in the DOM simultaneously; the editor region renders the active tab's document. Run — fails.
- [x] 3.2 (GREEN) Implement `components/EditorWorkspace.vue`: two-pane layout hosting the picker (`DocumentBasicFilter` + `DocumentTable`, reused from the former `Library.vue`) on one side and `EditorTabStrip` + the active-tab editor pane (`TextEditorCard`) on the other. New Entry / bulk edit / bulk delete / embed-chunk controls folded into the picker so no `Library.vue` functionality is lost. Run 3.1 — passes.
- [x] 3.3 (GREEN) Mount `EditorWorkspace` as the `/library` route (replacing the former `Library.vue` view) and remove the `GlobalEditorWindows` `pointer-events: none` overlay from `App.vue`. Console-visibility height logic in `App.vue` left untouched (workspace lives inside the existing `<main>`). Verified: console toggle still resizes the main area.
- [x] 3.4 Save path (`handleSave`) and API init moved from `GlobalEditorWindows.vue` into `EditorWorkspace.vue`; on successful save it calls `store.markSaved(tab.id)`, clearing the dirty indicator (asserted indirectly via dirty-tracking tests; manual save→clear in 6.4).

## 4. Close confirmation for unsaved edits

- [x] 4.1 (RED) `components/EditorWorkspaceClose.spec.ts`: clean tab closes immediately with no dialog; dirty tab shows dialog + stays until confirmed; cancel keeps tab & content; confirm closes. Run — fails.
- [x] 4.2 (GREEN) Confirmation flow implemented in `EditorWorkspace.vue` (DaisyUI `modal` dialog); `EditorTabStrip` emits `requestClose`, workspace decides confirm-vs-immediate on `tab.isDirty`. Old `GlobalEditorWindows` `TODO` discard removed with the file. Run 4.1 — passes (4/4).

## 5. Cleanup

- [x] 5.1 Deleted the superseded floating-window code: `stores/editorWindows.ts`, `components/GlobalEditorWindows.vue`, `components/TextEditorWindow.vue`, and `views/Library.vue` (its functionality folded into `EditorWorkspace.vue`). No live references remain.
- [x] 5.2 `corepack yarn knip`: no new unused *files* and no orphans introduced. Only new flag is the exported `EditorTabConfig` type (intentional public store type, mirrors the old exported `EditorWindowConfig`). Pre-existing proto/export noise unchanged.

## 6. Verification (maps to spec requirements)

- [x] 6.1 **Docked two-pane workspace**: `EditorWorkspace.spec.ts` asserts picker + editor regions coexist; no `useDraggable`/`position:fixed`/`zIndex` anywhere in the new components (grep-verified; deleted with `TextEditorWindow.vue`). [AUTOMATED — visual confirm still advised in a running app]
- [x] 6.2 **Tab strip**: `EditorTabStrip.spec.ts` asserts N tabs, one `tab-active`, click switches active. [AUTOMATED]
- [x] 6.3 **Open or focus from the picker**: `editorTabs.spec.ts` dedup tests — unopened → new active tab, already-open → existing focused, no duplicate. [AUTOMATED]
- [x] 6.4 **Unsaved-change indicator**: `editorTabs.spec.ts` + `EditorTabStrip.spec.ts` — edit → `isDirty`/`●`; `markSaved` clears. Save path calls `markSaved`. [AUTOMATED]
- [x] 6.5 **Confirm before discarding**: `EditorWorkspaceClose.spec.ts` — all four branches (prompt/cancel/confirm/clean-no-prompt). [AUTOMATED]
- [x] 6.6 **Chunk overlays intact**: `TextEditor.vue` is byte-for-byte unchanged (git-verified) and still rendered via `TextEditorCard` inside the active tab, so chunk widgets/decorations are unaffected. [STRUCTURAL — visual confirm advised]
- [~] 6.7 Full suite green: `corepack yarn test` → 82 passed (15 files). `lint` 28→24 problems (−4; 0 in changed files). `vue-tsc -b` 76→72 errors (−4; 0 in changed files). NOTE: "type-checks/build clean" is unmet because master carries 72 pre-existing errors (GraphView, PdfUpload, etc.) that gate `yarn build`; this change introduces none. See the recalibration note at the top of this file.
