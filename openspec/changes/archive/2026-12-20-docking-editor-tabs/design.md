## Context

See proposal.md — Why. The editor shell today is a floating-window system: `stores/editorWindows.ts` holds `windows[]` with per-window `x`, `y`, `zIndex`, and `isMinimized`; `TextEditorWindow.vue` wires `useDraggable` and renders at `position: fixed`; `GlobalEditorWindows.vue` is mounted in `App.vue` as a sibling of `<router-view>` inside a `pointer-events: none` overlay. Documents are opened by calling `openWindow(...)` from `Library.vue` (fetches content first) and `DocumentNewEntryButton.vue` (blank). Saving lives in `GlobalEditorWindows.handleSave`, and the current close-on-discard path carries a literal `TODO: Add confirmation dialog for unsaved changes`.

Constraints that shape the approach:
- The CodeMirror editor and its chunk-boundary overlays (`TextEditor.vue`) depend on character offsets into the markdown source and on CM6 `StateField`/`Decoration` machinery. They sit strictly below the shell and must be carried over untouched.
- Prototyping stage: the store is in-memory only; there is no persisted layout to migrate.

## Goals / Non-Goals

**Goals:**
1. Present open documents as a docked tab strip over one editor pane, with the document picker visible beside it (Option 2 from exploration).
2. Reshape the editor store from a window/geometry model to a tab model with a single `activeTabId`, preserving the existing open/save/discard call sites' intent.
3. Reuse the existing Library table as the docked picker and the existing `TextEditor`/`TextEditorCard` as the active-tab pane, so the diff is concentrated in shell/layout code.
4. Add unsaved-change confirmation on tab close.

**Non-Goals:**
- Split panes / side-by-side editors (explicitly deferred).
- `Ctrl-P` quick-open command palette (separate later change; the docked Library picker is the opening mechanism for this change).
- Persisting open tabs or layout across reloads (separate later change).
- Any change to `TextEditor.vue`, chunk overlays, or the embedding pipeline.
- Any backend / proto / Python change.

## Decisions

### Reshape the existing store rather than add a parallel one

`stores/editorWindows.ts` becomes the tab store (renamed to `stores/editorTabs.ts` for honesty). Fields `x`, `y`, `zIndex`, `isMinimized` and the cascade helper are removed; `activeTabId: string | null`, tab ordering (array order), and `isDirty: boolean` per tab are added. `openWindow` becomes `openOrFocusTab`: if a tab with the same non-empty `documentId` exists, activate it and return its id; otherwise push a new tab and make it active.

Alternative considered: add a new `editorTabs` store beside the old one and migrate call sites gradually. Rejected — only two call sites open windows (`Library.vue`, `DocumentNewEntryButton.vue`) plus `GlobalEditorWindows.vue`; a parallel store doubles the state surface for no benefit at this size.

### Docked workspace is a layout pane, not a route

`App.vue` gains a workspace region beside `<router-view>` that hosts the picker + tab strip + editor pane. The editor is NOT moved behind its own route — keeping it as a persistent pane is what lets the picker and editor stay visible together (the requirement), and avoids editor state tearing down on navigation.

Alternative considered: make the editor its own `/editor` route that replaces the current view. Rejected — it hides the picker while editing and forces navigation to open each next document, which is the friction this change exists to remove.

### Dirty tracking driven by content-vs-saved comparison

A tab is dirty when its live editor content differs from the last-saved content for that tab (new/unsaved tabs with any content are dirty). The dirty flag is set on editor change and cleared on successful save in the save handler. This keeps the indicator and the close-confirmation decision reading the same single source of truth.

Alternative considered: a monotonic "touched since open" flag. Rejected — it would keep showing dirty after an edit is undone back to the saved state, producing false confirmation prompts.

### Confirmation via the existing modal/dialog convention

The close path checks the tab's dirty flag; if dirty, it shows a confirmation dialog (same DaisyUI modal pattern already used elsewhere in the UI) and only closes on confirm. Clean tabs close with no prompt.

Alternative considered: `window.confirm`. Rejected — inconsistent with the app's themed modal UX and harder to test.

## Risks / Trade-offs

- Reshaping the shared store touches every editor call site at once (`Library.vue`, `DocumentNewEntryButton.vue`, `GlobalEditorWindows.vue`, `TextEditorWindow.vue`). → Mitigated by: the call sites are few and already enumerated; existing store specs (`editorWindows.spec.ts`) plus new tab-model tests are written first (red/green) so regressions surface immediately.
- Carrying `TextEditorWindow.vue` over while stripping its drag/geometry role risks leftover window chrome. → Acceptable: the component is reduced to an active-tab pane wrapper; if the reduction is awkward, it can be replaced by the new workspace pane component without affecting `TextEditor.vue` beneath it.
- Layout surgery in `App.vue` interacts with the existing console-visibility height logic (`50vh`/`100vh`). → Mitigated by: the workspace occupies the main content area the same way the current overlay did; the console height behavior is preserved, verified by opening the console with tabs open.
