# slop_ramus — Implementation Status

Comprehensive inventory of what's implemented, what's missing for feature
parity with the original Ramus (Java), and test coverage.

Last updated: after commit `8e71ddb` (text sizes) + arrow junctions.

Changes since the first revision (`34a6f0d` → `74ecac8`): typed sector
visual fields (the modern format a user-supplied file uses), canvas panning,
bundled theme-aware toolbar icons, New Model, Export All Levels, arrow
grab-priority fix, safe numeric conversion helpers.

---

## 0. Conventions that must NOT be "fixed"

Linters report the identifiers below as typos. They are **verbatim upstream
names** — Ramus's RSF schema, its Java sources, or the file/tool contract the
tests pin. Renaming any of them breaks round-trips, byte-identical saves, or
the public tool interface. Keep the spelling; add new exceptions to this table.

| Identifier | Origin | Why it must stay |
|---|---|---|
| `tilda`, `show_tilda`, `tilda_pos`, `tilda_point`, `_paint_tilda` | Ramus sector column `TILDA_POS` (`PaintSector`) | 144 test references; MCP tool args and the document format both use `show_tilda` / `tilda_pos` |
| `TEXT_HIEGHT`, `TEXT_ALIGMENT` | Real `attribute_sector_properties` columns | They are the XML field names read from actual `.rsf` archives (`TEXT_ALIGMENT` is spelled that way in Ramus's own `report-common/.../Attribute.java`) |
| `is_dlevel` | Ramus's "decomposition level" crosspoint flag | Serialized in `.idef0.json` (schema + tests) |
| `attribute_visual_datas.xml`, `attribute_function_ouners.xml`, `attribute_any_to_any_elements.xml` | Real archive table paths | Looked up by exact path inside the ZIP |
| `datas` (inside `attribute_visual_datas`) | Upstream table name | Same |
| `AUTOR_T`, `PROJECT_T` | Ramus's resource keys | Resolve the title-block labels |
| `legacy_id`, `stream_id`, `text_bounds` | This project's on-disk contract | Asserted by the JSON schema and tests |

Rationale: we reimplement a format other software still reads. Matching the
upstream spelling *is* the compatibility guarantee.

---

## 1. What IS implemented

### Core domain model (`slop_ramus/core/`)

| Feature | Status | Notes |
|---------|--------|-------|
| ActivityBox (id, name, bounds, node_number, status, colors, font) | ✅ | Full dataclass with dict round-trip |
| ArrowSegment (id, stream, points, ports, text_bounds, tilda, stroke, color, font) | ✅ | Per-arrow font (name/size/style) |
| Port (side, connection_type, activity_id, crosspoint_id, tunnel_type) | ✅ | BORDER / FUNCTION / SPOT |
| Crosspoint (fork/join, is_dlevel, in/out segment lists) | ✅ | Data model only; no GUI creation |
| Stream (global dictionary of arrow labels) | ✅ | |
| Diagram (hierarchical, child_diagrams, find/search) | ✅ | Full recursion |
| ICOM balance validator (FIPS 183 / GOST R 50.1.028) | ✅ | Multi-set (stream_name, side) conservation |
| Decomposition with 30px boundary stubs | ✅ | Proportional port projection, node-index derivation. ALL attached arrows are transferred (tunneled included, matching `MovingArea.addLevel()`); the stub keeps the parent's tunnel type and font |
| Decomposition visual sync | ✅ | `sync_boundary_visuals` copies colour/stroke/font onto an existing child's stubs. `sync_all_boundary_visuals` runs on file load so old models recolour retroactively, and an arrow edit repaints its stub. Re-decomposing a decomposed box syncs instead of creating a duplicate child (the original refuses, `Function.isLocked()`). Deliberate deviation: the original copies visuals only at `addLevel()`, so it never propagates a later recolour |
| Manhattan router (PointBuilder port) | ✅ | All 4 port-pair cases, feedback loops, obstacles |
| Visual geometry (ArrowPainter port) | ✅ | 21 line styles, tildas, tunnels, arrowheads, corner arcs |
| Tilda squiggle rendering | ✅ | `_paint_tilda` draws the label-to-shaft squiggle when `show_tilda` is set: anchor disc + 3-segment zigzag, attached at `tilda_pos` along the shaft by arc length (`point_at_fraction`, mirroring `TildaPos.getPoint()`). Skipped when the label has no bounds. Deviation: disc radius is `max(1.5, lw*0.75)` where the original's `max(lw*1.5, 2)` *diameter* gives `max(1.0, lw*0.75)` |

### Persistence (`slop_ramus/persistence/`)

| Feature | Status | Notes |
|---------|--------|-------|
| RSF load (V2+ tabular schema) | ✅ | Full model hierarchy, streams, fonts, colors |
| RSF load (V1 binary visual data fallback) | ✅ | Legacy blob parser |
| RSF save (merge into loaded archive) | ✅ | Untouched files byte-identical; only managed tables rewritten |
| RSF save (blank archive for new files) | ✅ | Carries infrastructure tables (qualifiers_attributes etc.) |
| Typed sector visual fields (modern format) | ✅ | `STROKE_KIND`/`STROKE_WIDTH`/`STROKE_DASH`/`STROKE_TYPE`/`FONT_*`/`COLOR` decoded on load and written on save; the VISUAL_ATTRIBUTES blob is the fallback. A user-supplied file (`to_be.rsf`, not shipped) used this format for 39/39 sectors. |
| VISUAL_ATTRIBUTES blob codec | ✅ | Stroke + font + color, DataSaver layout, both encode and decode (legacy fallback). Shared color/font indexes resolve per file through `_VisualMemory`, matching `DataLoader.MemoryData` |
| ByteA codec (XOR 0x80 hex) | ✅ | |
| TableToXML / XMLToTable | ✅ | Zero-whitespace data section (original SAX parser compatible) |
| Java Properties codec | ✅ | For application_metadata.xml / sequences.xml |
| .idef0.json (native, JSON Schema 2020-12) | ✅ | Full hierarchy, deterministic key ordering, validation |
| Doc format (MCP document JSON) | ✅ | Flat single-level, arrow endpoint descriptors |
| Per-activity font round-trip (RSF/JSON/doc) | ✅ | Dialog/9 or /10 loaded from real files |
| Per-arrow font round-trip (RSF/JSON/doc) | ✅ | Via VISUAL_ATTRIBUTES blob |
| SHOW_TEXT=0 (hidden labels on merged-arrow branches) | ✅ | Fixed — `or 1` fallback bug |
| OSError → ValueError on unreadable/save-failing archives | ✅ | Cleaner error surface |
| Compatible with original Ramus engine | ✅ | Verified via MemoryDatabase + FileIEngineImpl: `as_is.rsf` opens, and **our round-trip of it also opens**. A user-supplied `to_be.rsf` (not shipped) failed on a pre-existing `Attribute.IDEF0.TextLabel` plugin check (file written by a different Ramus build); our round-trip preserves that metadata verbatim, so it fails identically — no regression. |

### Rendering (`slop_ramus/render.py`)

| Feature | Status | Notes |
|---------|--------|-------|
| IDEF0 sheet (header, client area, footer) | ✅ | Cream #FFFFEB background, correct metrics |
| Title-block header (AUTHOR/PROJECT/DATE/REV/STATUS/READER) | ✅ | Vertically centred rows, integer division |
| WORKING PAPERS row | ✅ | 5px clear gap from border |
| Project name (shrinks to fit) | ✅ | Wrapped + top-aligned, no overlap |
| Activity boxes (fill, border, name, node code, tick) | ✅ | Cosmetic pen, auto-shrink font, tight fit |
| Arrows (single cosmetic-pen polyline) | ✅ | Uniform 1px at every zoom, no 45° segments |
| Rounded arrow bends | ✅ | Every interior corner is drawn as a circular fillet (`ARROW_ROTATE_WIDTH = 5 pt`), matching `ArrowPainter`'s corner arcs, instead of a hard miter. The core already exposed the geometry (`compute_corner_arc`); `render._stroke_shaft` now builds a `QPainterPath` of tangent-in -> sampled arc -> tangent-out per bend. The radius self-clamps to half the shorter leg, so tight elbows cannot overlap. Verified by pixel probes (vertex cut, arc inked, legs intact) and a zoomed visual check |
| Arrowheads (6×8pt, only at function entries) | ✅ | |
| Arrow labels (per-arrow font, effective bounds) | ✅ | Default 8pt (legacy DEFAULT_ARROW_FONT). The drawn height is the WRAPPED TEXT height, not the stored `text_height`: real files carry generous label boxes (a user-supplied file stores 25-26px for 9-18px of text, median slack 14px in the original), which left an empty band above and below every caption. Measured now: rect 9/18px vs ink 7.2-16.5px, i.e. 1.5-3.2px of font-metric slack. Text that outgrows its old box still grows the rect, so nothing clips. The editor's label selection rect and resize handle use the same tight bounds |
| Merged-arrow labels (SHOW_TEXT=0 hides branches) | ✅ | |
| PNG export (offscreen Qt) | ✅ | Via MCP server / editor / viewer |
| SVG export (offscreen Qt) | ✅ | |

### Editor GUI (`slop_ramus/editor.py`, `slop_ramus/dialogs.py`)

| Feature | Status | Notes |
|---------|--------|-------|
| Box add (double-click, staircase placement) | ✅ | |
| Box move (drag, snap-to-grid) | ✅ | Connected arrows ride along, keeping each pin's FRACTION along its face (`IDEF0Object.setAddedSectorPosWC`), so moving a block past its inputs does not pile them onto the edge |
| Box resize (8 handles, min 60×40) | ✅ | Connected arrows ride along, pin fraction preserved |
| Box delete (with connected-arrow cleanup) | ✅ | |
| Box rename (F2, double-click) | ✅ | |
| Arrow drawing (port hotspot drag) | ✅ | ICOM direction semantics |
| Arrow drawing (border-strip spawn) | ✅ | |
| Arrow drawing (two-click Arrow tool) | ✅ | |
| Arrow tip re-attach (drag handle to new target) | ✅ | Geometric face detection, re-route |
| Arrow shaft move (plain drag slides segment) | ✅ | Face/border clamped; shaft grab wins over an overlapping label |
| Arrow shaft break (Ctrl+drag inserts waypoint) | ✅ | |
| Arrow waypoint drag (interior handles) | ✅ | |
| Arrow label move/resize | ✅ | |
| Arrow delete | ✅ | |
| Undo/redo (command stack) | ✅ | All edits are single undoable commands |
| Zoom (wheel, Ctrl+/-, fit) | ✅ | |
| Canvas panning (middle-click drag, Space+drag) | ✅ | Application-level Space filter so it works regardless of focus |
| Snap to grid (toggle, 3px) | ✅ | |
| Hierarchy navigation (drill down, go up, breadcrumbs) | ✅ | |
| Decompose activity (Ctrl+D) | ✅ | |
| Overlap highlighting (toolbar toggle / Ctrl+Shift+O) | ✅ | `core/overlaps.py` finds every pair of colliding objects (activity boxes and arrow labels) using strict area overlap — touching edges do not count. Flagged objects get a solid red frame plus a translucent wash of the shared area. Recomputes live on every model change, so moving an object clears its outline without re-clicking. The toggle clears everything when switched off and re-checks from scratch on the next click. |
| Diagnostics (Ctrl+E: FIPS 183 box count, ICOM balance) | ✅ | |
| Activity properties dialog (name, node#, function type, colors, font) | ✅ | The type combo lists every `FunctionType`; the change is one undo step |
| Add External Reference / Add Data Store (Diagrams menu) | ✅ | Creates the box with the type already set and its outline drawn; neither can be decomposed |
| Arrow properties dialog (text, tilda, color, line style, font, bounds) | ✅ | `show_tilda` / `tilda_pos` toggle now repaints the arrow |
| Settings drawer (slides from right) | ✅ | `slop_ramus/app_settings.py` persists the options to `editor.json` in the app config dir (`%APPDATA%`, `~/Library/Application Support`, `$XDG_CONFIG_HOME`/`~/.config`; `RAMUS_CONFIG_DIR` overrides). Sections: auto-fit, arrow thickness, and **New arrows** defaults (transparent label, label alignment, label font size). A read-only home directory falls back to defaults instead of failing. |
| Auto-fit box to text (grows box, never shrinks font) | ✅ | Tight fit, dynamic resize clamp |
| New-arrow defaults applied at creation | ✅ | Transparent label, label alignment and font size seed every arrow drawn on the canvas (`new_arrow_defaults()`); existing arrows keep their own properties |
| Drawer colours follow the theme | ✅ | `slop_ramus/palette.py` computes the stylesheet from the live `QPalette`: background, child text and hint colour are all explicit. Hints are the normal text colour blended toward the background as far as WCAG AA (4.5:1) allows. Replaces `color: palette(dark)`, which is near-black on a dark theme, and the stylesheet-only background that left checkbox labels black. Verified by pixel probes: light `#707070` on `#faf9f8` = 4.71, dark `#929292` on `#2b2b2b` = 4.55, labels/buttons `#e6e6e6` = 11.3 |
| Apply to this diagram (reformat) | ✅ | Two buttons at the bottom of the drawer: **Label style to all arrows** (`apply_label_style_to_all`) and **Fit all boxes to text** (`fit_all_boxes_now`). Each is ONE undo step (`CompositeCommand`/`AutoscaleBlocksCommand`), touches only the level on screen, skips objects that already match, and reports the count in the status bar. Box fitting ignores the auto-fit toggle because it is an explicit request |
| Save to .rsf / .idef0.json / doc JSON | ✅ | Round-trip verified |
| New model (toolbar New) | ✅ | |
| Export all levels (PNG/SVG, whole hierarchy) | ✅ | |
| Bundled Breeze toolbar icons | ✅ | SVG icons in `slop_ramus/icons/`, recoloured to the current palette text colour so they stay visible on dark themes |
| Canvas filled with sheet cream | ✅ | |

### Viewer GUI (`slop_ramus/viewer.py`)

| Feature | Status | Notes |
|---------|--------|-------|
| Open .rsf / .idef0.json / doc JSON | ✅ | |
| Click-to-inspect (boxes, arrows) | ✅ | |
| PNG/SVG export | ✅ | |

### MCP server

The headless stdio server (`slop_ramus/mcp/server.py`) was removed: it could
not open a real `.rsf` model, only its own JSON document, so the live server
below is the only MCP surface.

### Live MCP server (`slop_ramus/mcp/live.py` + `transport.py` + `mcp_dialog.py`)

A second, richer server that attaches to the **running editor** and edits the
live document. Nothing listens until it is enabled (toolbar **MCP server**
button or *File → MCP Server…*); each enable mints a fresh bearer token.

| Feature | Status | Notes |
|---------|--------|-------|
| Transport | ✅ | Official `mcp` SDK, Streamable HTTP, stateless, JSON responses |
| Security | ✅ | Loopback-only Host allow-list, `Origin` refused (blocks browser/DNS-rebinding), bearer token via `compare_digest`, 256 KB body cap |
| Constant token + port | ✅ | `mcp/settings.py` persists `{token, port, autostart, allow_writes}` in `mcp.json` under the user config dir (`%APPDATA%`, `~/Library/Application Support`, `$XDG_CONFIG_HOME`/`~/.config`), file 0600 in a 0700 dir. The token is created once and reused, so an agent's client configuration never has to be edited again. "New token…" rotates it; `RAMUS_MCP_TOKEN` / `RAMUS_MCP_PORT` / `RAMUS_MCP_CONFIG_DIR` override without writing secrets to disk. If the directory is read-only the session still works and the dialog says so instead of pretending |
| Autostart | ✅ | "Start automatically when the editor opens" is persisted; the listener comes up with the window so the saved URL stays valid |
| Access modes | ✅ | Read-only by default; write tools are only *registered* when the user enables edits |
| Optimistic concurrency | ✅ | Every mutation must echo `expected_revision`; stale requests are rejected. Revision increments on any document change, including human edits |
| Real-time | ✅ | Edits land in the open window immediately; `wait_for_change` long-polls the revision (never blocks Qt) |
| Thread safety | ✅ | Every document access is queued onto the Qt thread; HTTP thread never touches a `Diagram` |
| Revocation | ✅ | `generation` counter invalidates in-flight work on stop/restart |
| Busy guard | ✅ | Mutations refused while a modal dialog is open or the mouse is held |
| Read tools | ✅ | `get_model`, `list_levels`, `get_diagram`, `get_activity`, `get_selection`, `find`, `validate`, `find_overlaps`, `list_owners`, `render_svg`, `export_diagram`, `export_model`, `wait_for_change`, `get_guide` |
| Write tools | ✅ | `add_activity`, `set_activity`, `delete_activity`, `add_arrow`, `set_arrow`, `move_arrow`, `move_arrow_label`, `break_arrow`, `delete_arrow`, `detach_arrow_end`, `apply_label_style`, `fit_boxes`, `move_activities`, `rename_stream`, `duplicate_activity`, `decompose_activity`, `undecompose_activity`, `set_level_type`, `set_view`, `undo`, `redo` |
| Export | ✅ | `export_diagram` returns SVG text or base64 PNG inline and writes only when a `path` is given; `export_model` writes the whole hierarchy as `rsf`, `idef0` or `doc` to an explicit path |
| Moving | ✅ | `move_arrow` translates the polyline; with `segment=N` it slides just that segment perpendicular to its run (stays orthogonal, same rule as the desktop drag); `move_arrow_label` translates the text bounds, creating defaults when absent |
| Resources | ✅ | `ramus://model` (JSON), `ramus://model/svg` (live SVG) |
| Prompt | ✅ | `model-review` (FIPS 183 / ICOM review workflow) |
| In-server docs | ✅ | `mcp/guide.py` ships the IDEF0 guide (3.3 KB, 8 sections) so no project instructions are needed in an agent's global config. Delivered three ways because hosts differ: the `initialize` instructions carry a 460-char brief whose first line doubles as the server summary; `get_guide(section="")` returns the full text or one section; `ramus://guide` mirrors it as a resource. `get_model` adds a one-line pointer so the obvious first call discovers it. Example: `get_guide {"section": "icom"}` |
| Settings tests | ✅ | `tests/unit/test_mcp_settings.py` — 19 tests: location resolution, round-trip, 0600/0700 permissions, token creation then reuse, rotation, env overrides, read-only directory behaviour, port defaults/validation, autostart |
| Overlaps | ✅ | `find_overlaps(node="")` returns the same detector's output as text: each colliding pair with both objects' kind/id/name/bounds plus the overlapping rectangle; `clean` and `problem_levels` summarise it. The GUI toggle and this tool share `core/overlaps.py`, so they never disagree |
| No file access | ✅ | SVG is returned inline; no paths are exposed or accepted |
| Tests | ✅ | `tests/e2e/test_mcp_live.py` — 38 tests: every tool, revision protocol, read-only gating, auth/Host/Origin hardening, and a full SDK-client round-trip proving a live edit reaches the GUI |

---

## 2. What is NOT implemented (feature parity gaps)

### IDEF0-specific features in original Ramus

| Feature | Priority | Notes |
|---------|----------|-------|
| ~~Tunnel arrow editing~~ | ✅ | **Implemented.** Start/End combos in the arrow properties dialog offer None / Hard `[ ]` / Soft `( )` / Soft local `( )`, applied as one undoable command and also settable through MCP `set_arrow`. Tunnels are **rendered** too (`render._paint_tunnels`): brackets are drawn at whichever ends carry one, using the ported `compute_tunnel_geometry`. The original edits one end at a time via `ArrowTunnelDialog`, which actually only *resolves* a tunnel (HARD is its default value 0); offering both ends is a superset. |
| ~~Junction creation~~ | ✅ | **Implemented.** Dragging an arrow end onto another arrow's shaft splits the shaft and creates a crosspoint there (the original's `splitSector` / "point on another sector" path). Two arrows arriving = join (ONE_OUT); two leaving = fork (ONE_IN). Undoable. |
| Straight arrows carry their label | ✅ | Moving an arrow with **no breaks** (two points that shift by the same vector) translates its label by the same delta, as the original does. `straight_arrow_label_delta()` decides; `ArrowPointsCommand(..., label_delta=)` applies it inside the same undo step. Bent arrows keep their label where the user placed it. Applies to the desktop shaft slide and to MCP `move_arrow` (with and without `segment`) |
| Junction rendering | ✅ | Verified against a render: arrows join as a clean T with **no arrowhead at the junction** and an arrowhead only where the line enters a box — matching the original. |
| ~~Alternative text (per-sector label override)~~ | ✅ | **Implemented.** `ArrowSegment.alternative_text` is read from RSF `ALTERNATIVE_TEXT`, edited in the arrow dialog, drawn instead of the sector name when non-empty (as `MovingLabel.getText` does), and written back instead of the stream name we used to inject. |
| ~~Arrow text alignment~~ | ✅ | **Implemented.** RSF `TEXT_ALIGMENT` 0/1/2 maps to `left`/`center`/`right`; exposed in the dialog and honoured by the renderer. |
| ~~Transparent label background~~ | ✅ | **Implemented.** RSF `TRANSPARENT`; a non-transparent label now paints the sheet background behind its text (like `MovingText.paintText`), a transparent one lets what it covers show through. |
| ~~Decomposition type (IDEF0 vs DFD vs role-based)~~ | ✅ | `DiagramType` carries all three (`idef0`/`dfd`/`dfds`). Ramus offers the choice at creation only (`NewProjectDialog`, three radios with IDEF0 preselected, and `ContextMasterDialog` when a box is first decomposed); we ask on the start-up screen (`startup.NotationChooser`) and in `DecomposeDialog`, and unlike the original a level can also be retyped later (`Diagram → Level notation`). |
| Function status | 🟡 **storage only** | `FunctionStatus` (Ramus' names, incl. `recomended`) + `ActivityBox.status`; read from `attribute_statuses.TYPE` and written back on save (verified: 24 rows on the Enterprise model). **Not yet:** dialog row, title-block marker, JSON/MCP surface. Not visible on a sheet until a level's function has a non-`working` status. |
| Function owner | 🟡 **storage only** | `ActivityBox.owner`/`owner_id`; read from `attribute_function_ouners.OUNER_ID`, name resolved from the model's element list, written back (owner attribute id taken from the file - it differs per archive). Owners are **elements** of the model's owner list, not free text, so a selector can only offer existing ones. **Not yet:** dialog selector, JSON/MCP surface. Never drawn on the sheet. |
| ~~Function type~~ | ✅ | **Implemented.** `FunctionType` mirrors Ramus' `Function.TYPE_*` (0 `process_komplex`, 1 `process`, 2 `process_part`, 3 `operation`, 4 `action`, 1001 `external_reference`, 1002 `data_store`, 1003 `dfds_role`), stored in RSF `attribute_function_types.xml` (`TYPE` column, attribute `F_TYPE` = 28) and only written when this model's types differ, so an untouched file keeps that table byte-identical. An absent row means `process` (`NFunction.getType`), which is what real files rely on. Editable in the activity dialog, in the .idef0.json schema, and through MCP `add_activity`/`set_activity`. **Rendering** follows `dfd/visual/External.paint` and `DataStore.paint`: an external reference gets the second rule along its top and left edges, a data store a vertical divider whose left column holds the node code; process rows 0-4 draw as ordinary IDEF0 boxes, and `dfds_role` is stored but drawn plain (DFDS is out of scope). **Decomposition** is refused for non-process rows in both the desktop (`decompose_selected`) and MCP (`decompose_activity`), like `MovingArea.addLevel`. *Diagrams → Add External Reference / Add Data Store* create them. Deviation: Ramus creates an external reference at 20x12 (a DFD-palette size below this editor's 60x40 resize minimum), so they are created at the normal box size here. |
| ~~Model tree~~ | ✅ | **Implemented.** Left dock (`slop_ramus/model_tree.py`): one row per level, nested by decomposition, showing node index and activity name; a click opens that level and the highlighted row follows drill-down/go-up, edits, undo and file loads. The current level is opened so its own decompositions are visible. Toggle with the toolbar button or *View → Model Tree* (`Ctrl+Shift+M`). Drag-and-drop re-parenting is **not** implemented. |
| Context diagram master (A-0 wizard) | Low | Original has ContextMasterDialog (a template gallery). Its type half is now asked twice over: the start-up screen at launch (`NewProjectDialog`'s three radios, IDEF0 preselected) and `DecomposeDialog` when a level is created, which also asks the level's name. Still missing: the template gallery, and a name for a brand-new model (it starts as `Model`). |
| Parallel model creation | Low | Original has CreateParalelDialog. |

### DFD diagram support (in original, not in slop_ramus)

| Feature | Priority | Notes |
|---------|----------|-------|
| ~~DFD support — slice 1: decomposition type~~ | ✅ | **Implemented.** `DiagramType` (`idef0`/`dfd`/`dfds`) on `ActivityBox` and `Diagram`; read from `attribute_decomposition_types.TYPE` and written back (the table is marked dirty explicitly — without that the rows were written in memory and silently dropped). Decomposing asks for the type first (`DecomposeDialog`, seeded from the box) and records it on the parent function, which is where Ramus keeps it (`function.setDecompositionType`); `decompose_activity` inherits it as the fallback. Carried by the document JSON and the live MCP (`get_model` reports it, `set_activity` accepts it). Verified: DFD round-trips through a blank archive and through the Enterprise merge path; 330 unit/RSF/MCP tests pass. **No visual change yet** — a DFD level still draws IDEF0 rectangles until slice 2. |
| ~~DFD support — slice 2: process shape~~ | ✅ | **Implemented, corrected against the source.** `DFDFunction.paint` draws a **rounded rectangle** (20px radius) with the name fitted inside, a 15px corner diagonal for leaves and the node code right-aligned; `DFDFunctionEllipse` exists but nothing instantiates it, so an ellipse was never the real shape (an earlier version of this work drew one). Externals keep their 2px inner top/left rules (`dfd/visual/External.paint`), data stores their code column, and ports stay rectangular because `IDEF0Object.getX/getY` return the rectangle edge and `DFDFunction` does not override them. |
| ~~DFD support — slice 3: data stores and externals~~ | ✅ | Already drawn as Ramus does (`DataStore.paint`: rectangle with a code column; `External.paint`: rectangle with a second rule along the top/left). They stay rectangles on a DFD level, as in the original. |
| Attachment highlight (`paintTringle`) | ✅ | While an arrow is being placed, the face under the cursor is washed with the hotspot colour as the trapezoid `IDEF0Object.getTrianglePath` defines (inset = half the shorter side; the inner edge collapses to a point for wide boxes, as in the original). The painted box is part of the damage rect, so the highlight does not smear. |
| ~~DFD support — slice 4: ports, strips and balance~~ | ✅ | Ports are the rectangle faces (see slice 2). Border strips follow `MovingArea.getBorderType`: on an IDEF0 level a sector may START only from left/top/bottom and END only at the right; DFD/DFDS levels allow every strip both ways, and endpoint drags use the rule of the tip being dragged. `canAddOnContext` is enforced (a single-box IDEF0 context refuses a second process box; DFD/DFDS do not). FIPS 183 / ICOM rules are skipped for DFD levels (`NOT_IDEF0_LEVEL`) and MCP `validate` omits the ICOM balance there. |
| ~~DFDS (role-based)~~ | ✅ | A `dfds` level draws `DFDS_ROLE` functions as rounded rectangles (`DFDSRole.paint`, 4 px radius); other functions and the whole IDEF0/DFD behaviour are unchanged. Verified by pixel diff: only the corners change, and a plain function renders identically on either notation. |

### DFD/DFDS audit against the Java source

Each rule below was read from the named class and is covered by a test.

| Rule | Source | Where it lives |
|------|--------|----------------|
| Process = rounded rectangle, 20px radius; leaf tick 15px in the top-left; node code bottom-right | `DFDFunction.paint` | `render._paint_activity` |
| `DFDFunctionEllipse` is dead code (nothing instantiates it) | grep of `new DFDFunctionEllipse` | ellipse rendering removed |
| Ports are rectangle edges (`getX`/`getY` return the box side) | `IDEF0Object.getX/getY` | `project_onto_face` |
| External = rectangle + rules 2px inside top/left; code 3px in, left-aligned | `dfd/visual/External.paint` | `render._paint_activity` |
| Data store = rectangle, column `code_width+1` (20 when no code), code left/centre | `dfd/visual/DataStore.paint` | `render._data_store_divider` |
| New data store is half height | `MovingArea.createFunctionalObject` | `add_box_staircase` |
| DFDS role = rounded 4px; DFDS function = plain rectangle | `DFDSRole.paint`, `DFDSFunction.paint` | `render._paint_activity` |
| Border strips are directional per phase; DFD/DFDS allow all four both ways; endpoint drags follow the dragged tip | `MovingArea.getBorderType` | `EditorCanvas._border_strip_at`, `_finish_endpoint_drag` |
| A single-box IDEF0 context refuses another process box; DFD/DFDS do not | `MovingArea.canAddOnContext` | `EditorWindow.can_add_box` |
| Attachment highlight = trapezoid (`min/2` inset) over the face under the cursor | `IDEF0Object.getTrianglePath`, `paintTringle` | `_side_trapezoid`, `paintEvent` |
| The type is asked for before the level exists, seeded from the current level's type, then set on the function before the level is created | `MovingArea.down` -> `ContextMasterDialog.getDecompositionType`, `IDEFPanel.openTabNActive` | `DecomposeDialog`, `DecomposeCommand` |

### DFDS detail

| Feature | Status | Notes |
|---------|--------|-------|
| Level notation | ✅ | `set_level_type` / dialog / `decomposition_type` round-trip for `dfds` too. |
| Role boxes | ✅ | Rounded rectangle for `dfds_role`. |
| DFDS names (`DFDSName`: short / long / terms) | ⬜ | Ramus stores a DFDS function's name as an object with a short name (drawn in the box), a long name and terms, and `DFDSFunction.paint` lays out all three. Our model has a single `name` and the RSF round-trip has no field for the others, so this needs a data-model addition, not just rendering. Not implemented. |
| DFDS role drag-and-drop | ⬜ | `MovingArea` installs a `DropTarget` on DFDS levels so roles can be dragged onto the sheet from a tree. Our editor has no tree drag source, so there is nothing to drop. Not implemented. |
| DFDS objects (`DFDSObject`) | ⬜ | Not implemented: the DFDS object symbol. |

### Other original Ramus subsystems (not started)

| Feature | Priority | Notes |
|---------|----------|-------|
| Report engine (JSSP/DocBook/XML) | Low | Original: report-core, idef0-report-core. Generates HTML/PDF reports from model data. |
| Chart engine | Low | Original: chart-common, chart-core, chart-gui. Table charts, chart sets, chart links. |
| Excel import/export | Low | Original: excel-import-export module. |
| Print to PDF | Low | Original: print-to-pdf module. |
| Database storage (server mode) | Low | Original: database-storage, server, light-server, net-common. Multi-user editing. |
| Web service | Low | Original: web-service module. Browser-based viewer. |
| Project navigator | Low | Original: project-navigator module. |
| Script framework | Low | Original: script-framework module. |
| GUI qualifier framework | Low | Original: gui-qualifier module. General-purpose data editing panels. |

---

## 3. Test coverage

### Test inventory (1445 test functions; 482 unit + 117 GUI/render collected)

| File | Tests | What it covers |
|------|-------|----------------|
| `tests/e2e/test_tier1_features.py` | 205 | RSF ZIP structure, TableToXML/XMLToTable, ByteA codec, metadata, fonts, colors, rectangles, sectors, borders, points, hierarchy, model preferences, streams, crosspoints, visual data |
| `tests/e2e/test_tier2_boundaries.py` | 224 | Empty inputs, malformed XML, truncated data, boundary values, error recovery |
| `tests/e2e/test_tier3_combinations.py` | 60 | Cross-feature combinations (load+edit+save, multi-level hierarchy, stream+sector+border) |
| `tests/e2e/test_tier4_applications.py` | 25 | Real-world scenarios (full model round-trips, complex hierarchies) |
| `tests/e2e/test_editor_gui.py` | 94 | Box add/move/resize/delete/rename, arrow draw/reattach/shaft-move/break, undo/redo, dialogs, settings drawer, auto-fit, save formats, label marks, font round-trips, canvas panning, toolbar icon visibility in light+dark themes, shaft-grab-over-label priority, perpendicular slide keeping the port anchor, pin fractions preserved across move/resize |
| `tests/e2e/test_adversarial_m0_challenger1.py` | 110 | Malformed RSF: bad ZIP, bad XML, missing tables, wrong types |
| `tests/e2e/test_adversarial_m0_challenger2.py` | 37 | Edge cases: zero-size, negative coords, huge values, unicode |
| `tests/e2e/test_adversarial_m1_challenger1.py` | 96 | Persistence attacks: corrupt blobs, circular refs, id collisions |
| `tests/e2e/test_adversarial_m1_challenger2.py` | 32 | More persistence edge cases |
| `tests/e2e/test_render_text_fit.py` | 18 | Box text fitting (minimum size, tight fit, no slicing), arrow label growth, uniform strokes at all zooms, project name fits cell, tilda squiggle drawn on toggle |
| `tests/e2e/test_viewer_gui.py` | 9 | Viewer opens all 3 formats, click-to-inspect, export |
| `tests/e2e/test_smoke_infra.py` | 16 | Infrastructure sanity (imports, offscreen Qt, xvfb tooling) |
| `tests/unit/test_persistence_hardening.py` | 15 | Audit hardening: RSF decompression-bomb guard, defusedxml parser, mapper `save_diagram`/`load_diagram` called directly, `port_from_json` equivalence |
| `tests/unit/test_mcp_dialog.py` | 5 | MCP control dialog: starts disabled, enable/stop wiring, token rotation confirmation |
| `tests/unit/test_tunnel_editing.py` | 7 | Tunnel brackets: model accessors mirror ports, doc payload per end, JSON round-trip for all four types |
| `tests/test_font_parity.py` | 14 | Per-activity font round-trips (metamodel, JSON, RSF, doc format, real file), per-arrow font (dict, JSON, RSF, blob codec) |
| `tests/test_rsf_compat.py` | 5 | Original-Ramus compatibility: structure preservation, byte-identical round-trip, unmodelled elements survive, blank archive infrastructure, editor passes loaded archive |
| `tests/test_adversarial_json_persistence.py` | 93 | JSON schema validation, malformed JSON, missing fields |
| `tests/test_adversarial_persistence_m3_1.py` | 19 | RSF V1 fallback, attribute ID shifts, multi-diagram save |
| `tests/test_adversarial_visual_geometry_m2_2.py` | 125 | 21 line styles, tilda geometry, tunnel brackets, arrowheads, corner arcs |
| `tests/test_adversarial_challenger_m1_4.py` | 7 | Router edge cases |
| `tests/test_adversarial_challenger_m2_1.py` | 7 | ICOM balance edge cases |
| `tests/test_adversarial_challenger_m2_2.py` | 5 | Visual geometry edge cases |
| `tests/challenger_stress_test.py` | 7 | Stress: large models, many segments, deep hierarchy |

### What IS well-tested

- **RSF persistence round-trip**: load → save → load produces identical model; byte-identical for untouched files (verified against real original)
- **Original Ramus engine compatibility**: both original and our saved files open in MemoryDatabase + FileIEngineImpl (the real Java open path)
- **Text fitting**: box names never sliced, arrow labels grow to fit, project name shrinks to fit
- **Arrow rendering**: uniform 1px strokes at all zooms (no thickness change after turns)
- **Arrow editing**: tip re-attach, shaft move, Ctrl+drag break, waypoint drag — all with undo
- **Auto-fit**: tight box sizing, resize clamps to text minimum
- **Per-activity and per-arrow fonts**: full round-trip through all persistence formats
- **ICOM balance**: multi-set conservation, dangling sector detection
- **Manhattan routing**: all port-pair combinations, feedback loops
- **Adversarial input**: malformed RSF, corrupt blobs, boundary values

### What is NOT tested (known gaps)

| Gap | Risk | Notes |
| --- | --- | --- |
| Visual comparison with original GUI | Medium | No side-by-side screenshot diff against the running original app. Pixel-level differences may exist in header layout, box proportions, label positions. |
| ~~Tunnel arrow data round-trip~~ | ✅ | Covered by `tests/unit/test_tunnel_editing.py` (JSON round-trip for all four types, doc payload, model accessors) and pixel tests asserting the brackets actually render. |
| ~~Crosspoint creation via GUI~~ | ✅ | Now covered by 4 tests: `split_polyline_at`, `CreateJunctionCommand` (join + undo), fork case, and the interactive drag-onto-shaft path. |
| DFD diagram loading | Low | as_is.rsf is IDEF0-only. No DFD test file available. |
| Unicode in RSF table values | Low | Russian text works, but CJK/emoji/RTL untested. |
| Very large models (100+ activities) | Low | Stress test covers ~20 activities; original handles hundreds. |
| Multi-user concurrent editing | N/A | Not implemented; no test needed. |
| MCP server protocol compliance | Low | Tools work against doc JSON files, but no test runs the actual MCP protocol handshake. |
| Print/PDF export | N/A | Not implemented. |
| Report generation | N/A | Not implemented. |
| V1 RSF full fidelity | Low | V1 binary fallback parses sectors/points but not fonts/strokes/colors. |
| Typed visual fields round-trip | Medium | `decode_visual_from_fields` / the typed encode path are exercised only implicitly via user-supplied-file loading. No dedicated test asserts a typed-field save→load→original-engine round trip. |
| Canvas pan interactively (real mouse) | Low | Covered by a programmatic test; no QTest-driven space+drag sequence. |

---

## 4. Architecture summary

```text
slop_ramus/
├── __init__.py              # version
├── core/                    # pure-Python domain model (no GUI deps)
│   ├── metamodel.py         # Diagram, ActivityBox, ArrowSegment, Port, Crosspoint, Stream
│   ├── enums.py             # PortSide, ConnectionType, CrosspointType, TunnelType
│   ├── geometry.py          # Point, FRectangle, Ordinate
│   ├── balance.py           # ICOM balance validator (FIPS 183)
│   ├── decomposition.py     # decompose_activity, boundary stubs, node-index derivation
│   ├── router.py            # ManhattanRouter (PointBuilder port)
│   └── visual_geometry.py   # 21 line styles, tildas, tunnels, arrowheads
├── persistence/
│   ├── rsf_archive.py       # RSF ZIP container, metamodel mapper, blob codec
│   ├── rsf_xml.py            # TableToXML / XMLToTable (SAX-compatible format)
│   ├── rsf_bytea.py         # XOR 0x80 hex codec
│   └── json_persistence.py  # .idef0.json (Schema 2020-12)
├── render.py                # QPainter sheet renderer (header, boxes, arrows)
├── icons.py                 # bundled Breeze SVG icons, palette-aware recolouring
├── icons/*.svg              # icon assets (LGPL-3.0-or-later, see icons/README.md)
├── viewer.py                # read-only PySide6 viewer
├── editor.py                # full PySide6 editor (undo, dialogs, settings)
├── dialogs.py               # modal property dialogs (activity, arrow)
└── mcp/
```

**16,396 lines of Python** (excluding tests).
**1445 test functions** across 35 test files (482 unit + 963 e2e).

### Verification commands

```bash
# Unit + integration (fast)
python3 -m pytest tests/ -q --ignore=tests/e2e

# GUI/render (offscreen Qt)
QT_QPA_PLATFORM=offscreen python3 -m pytest \
  tests/e2e/test_editor_gui.py tests/e2e/test_render_text_fit.py \
  tests/e2e/test_viewer_gui.py tests/e2e/test_smoke_infra.py -q

# Original-Ramus engine compatibility (needs the Java build)
java -cp /home/username/Projects/ramus/local-client/build/libs/ramus.jar \
  /tmp/ramus_open_test/OpenTest.java <file.rsf>
```

## 5. Audit hardening

Changes from a full-code audit, in the order they were addressed.

| Area | What changed |
| --- | --- |
| Packaging | `pyproject.toml` with `requires-python = ">=3.12"`, declared deps (`PySide6`, `jsonschema`, `defusedxml`), an `mcp` extra for `mcp`/`pydantic`/`starlette` (only `slop_ramus.mcp.*` needs them), package data for the bundled SVG icons, and console scripts `slop-ramus`, `slop-ramus-viewer` |
| Logging | `slop_ramus/logs.py` + per-module `logging.getLogger(__name__)`; the three previously silent `except Exception: pass` blocks in `rsf_archive` now log; open/save failures in the editor and viewer log with a traceback before the dialog. `SLOP_RAMUS_LOG=DEBUG` raises verbosity; unset means `WARNING` (quiet GUI, nothing lost) |
| Archive safety | `RSFArchive.from_bytes` caps declared uncompressed size (256 MiB) and each entry's read (64 MiB), so a crafted `.rsf` cannot exhaust memory. The header can understate `file_size`, so the per-entry read is bounded too |
| XML safety | `.rsf` XML is parsed with `defusedxml.ElementTree` (blocks entity-expansion attacks), in both `rsf_xml` and `rsf_archive` |
| Dead code | Removed `_point_along`, `health_response`, `RSFTable.get_column`, `RSFTable.parse_from_file`, `Diagram.to_json`, `Diagram.from_json` (all verified unreferenced) |
| Duplication | `port_from_json` delegated to `Port.from_dict` (was a byte-identical 46-line copy); `_point_along` was a second implementation of `point_at_fraction` |
| Lint | `ruff` clean for `I`, `F`, `UP` across `slop_ramus/`; unused imports removed |
| Docs | Test counts in section 3 regenerated from `--collect-only` instead of hand-maintained |

New tests: `tests/unit/test_persistence_hardening.py` (15) and
`tests/unit/test_mcp_dialog.py` (5).

Known remaining items, deliberately left: the 18 pre-existing `BLE001`
blind-except sites are the deliberate graceful-degradation paths; and
`rsf_archive.load_diagram` (cc 136) is still the single most complex
function — it is covered end-to-end by the real-file round-trip tests, but
splitting it safely would need more fixtures than exist today.
