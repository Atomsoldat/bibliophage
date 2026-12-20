# Capability: editor-workspace

## Purpose

Defines how the web UI presents and navigates the set of documents a user has open for editing: a docked editor area with a tab strip, an always-visible document picker for opening and focusing documents, a single-active-tab model, and protection against losing unsaved edits when a tab is closed.

## ADDED Requirements

### Requirement: Docked two-pane workspace

The editor SHALL be presented as a docked workspace with two regions visible at the same time: a document picker region and an editor region. The editor SHALL NOT be presented as a floating, draggable, or minimizable window overlaid on other content.

#### Scenario: Picker and editor both visible while editing

- **WHEN** a user has at least one document open in the editor region
- **THEN** the document picker region remains visible alongside the editor region without the user navigating away from the editor

#### Scenario: No floating window affordances

- **WHEN** a document is open in the workspace
- **THEN** the editor is fixed in its docked region and offers no drag-to-move, minimize, or manual z-index-stacking controls

### Requirement: Tab strip over open documents

Open documents SHALL be represented as a row of tabs. Exactly one tab SHALL be active at any time, and the editor region SHALL show the content of the active tab. Selecting a tab SHALL make it the active tab.

#### Scenario: Selecting a tab activates its document

- **WHEN** a user clicks a tab that is not currently active
- **THEN** that tab becomes the active tab and the editor region shows that document's content

#### Scenario: One active tab at a time

- **WHEN** multiple documents are open
- **THEN** exactly one tab is marked active and the editor region shows only that tab's document

### Requirement: Open or focus from the document picker

Selecting a document in the picker SHALL open it as a tab. If a tab for that document is already open, selecting it in the picker SHALL focus (activate) the existing tab rather than opening a duplicate.

#### Scenario: Picker opens an unopened document

- **WHEN** a user selects a document in the picker that has no open tab
- **THEN** a new tab is opened for that document and becomes the active tab

#### Scenario: Picker focuses an already-open document

- **WHEN** a user selects a document in the picker that already has an open tab
- **THEN** no duplicate tab is created and the existing tab becomes the active tab

### Requirement: Unsaved-change indicator

A tab whose document has edits not yet saved SHALL display a visible dirty indicator distinguishing it from tabs with no unsaved edits. The indicator SHALL clear once the document is saved.

#### Scenario: Editing marks a tab dirty

- **WHEN** a user changes the content of the document in the active tab
- **THEN** that tab displays a dirty indicator

#### Scenario: Saving clears the indicator

- **WHEN** a dirty tab's document is saved successfully
- **THEN** that tab's dirty indicator is cleared

### Requirement: Confirm before discarding unsaved edits

Closing a tab that has unsaved edits SHALL prompt the user to confirm before the tab is closed and its edits discarded. Closing a tab with no unsaved edits SHALL close it immediately without a prompt.

#### Scenario: Closing a dirty tab prompts

- **WHEN** a user closes a tab that has unsaved edits
- **THEN** a confirmation prompt is shown, and the tab is closed and its edits discarded only if the user confirms

#### Scenario: Cancelling the prompt keeps the tab

- **WHEN** a user is shown the unsaved-changes confirmation and declines
- **THEN** the tab remains open with its edits intact

#### Scenario: Closing a clean tab does not prompt

- **WHEN** a user closes a tab that has no unsaved edits
- **THEN** the tab closes immediately with no confirmation prompt
