# The app contract

An app is one JSON object. A target that runs apps (the browser preview, the
exported web page, any other renderer) implements this contract: an A2UI
renderer for the surface, Monty for the handlers, and the host functions and
files the app is granted.

## Shape

```json
{
  "data": {"count": 0},
  "components": [
    {"id": "root", "component": "Column", "children": ["value", "plus"]},
    {"id": "value", "component": "Text", "text": {"@path": "/count"}},
    {"id": "plus_label", "component": "Text", "text": "+"},
    {"id": "plus", "component": "Button", "child": "plus_label",
     "action": {"event": {"name": "increment"}}}
  ],
  "handlers": {
    "increment": "def handle(state, event):\n    return {**state, \"count\": state[\"count\"] + 1}\n"
  },
  "grants": {"files": false, "fetch": [], "complete": false},
  "files": {},
  "hooks": {}
}
```

| Field | Meaning |
| --- | --- |
| `data` | The initial data model, a JSON object. |
| `components` | One A2UI surface, rooted at `root`, on the basic catalog with `FileUpload`, `FileDownload`, `Chart` and `Map`. |
| `handlers` | Monty source per action name. |
| `grants` | What the app may use: `files`, `fetch` origins, `complete`. Optional. |
| `files` | Starting files, name to text. Optional. |
| `hooks` | `start`, a handler run when the app starts. Optional. |

Unknown fields are refused.

## Handlers

- A handler is Monty source defining `handle(state, event)`. `state` is the
  data model, `event` the action's resolved context. Its return value is the
  new state and must be a JSON object.
- A button's `action.event.name` names its handler. A Button whose `checks`
  fail is disabled.
- Each handler runs in its own Monty checkout under `LIMITS`: 2 s of
  execution and 64 MiB of memory. Time spent waiting on a host call does not
  count against them.
- Monty's standard library includes json, math, re, datetime, collections,
  itertools, csv and pathlib, and has no `io` module: a handler parses CSV
  with `csv.DictReader(text.splitlines())`.
- `hooks.start`, when the app has it, is a handler run on the initial data
  with an empty event each time the app starts from it. Its result is the
  starting state, and its failure is reported as `hooks.start`'s. A target
  that resumes from saved data runs no hook.

## Grants and host functions

- Host functions are plain calls, never awaited. A function the app is not
  granted is not defined.
- `fetch(url: str) -> str` is a GET from one of the app's granted origins. An
  origin is `scheme://host[:port]` as a browser writes it. The reply must be
  text of at most 1 MiB.
- `complete(prompt: str) -> str` asks a model.
- Each call has its own limit, files 5 s, fetch 10 s, complete 60 s, and a
  handler 90 s in all. A timeout raises `TimeoutError` in the handler.

## Files

An app granted `files` has one flat directory, `/files`. `/files/<name>` is
the app's file `<name>`, a name matching `[A-Za-z0-9][A-Za-z0-9._-]{0,99}`.
Starting files are there until a write replaces them. Monty turns file
access, `open()` included, into eight OS calls, and a target answers exactly
these:

- `Path.read_text(p)`: the text. A missing file raises `FileNotFoundError`.
- `Path.write_text(p, s)`: replaces or creates the file.
- `Path.append_text(p, s)`: appends, creating a missing file.
- Both writes return the count of characters written, Python's `len(s)`.
- `Path.iterdir("/files")`: `/files/<name>` for each file, starting files
  included, sorted. On a file it raises `NotADirectoryError`.
- `Path.exists(p)` and `Path.is_file(p)`: whether the file exists.
  `Path.is_dir(p)` is false for a file. `/files` exists and is a directory,
  not a file.
- `open(p, mode)` with mode `r`, `w` or `a`, which Monty passes in canonical
  form: `r` raises `FileNotFoundError` for a missing file, `w` creates or
  empties the file, `a` creates a missing one, empty. It returns a
  `MontyFileHandle(p, mode)`. Monty then reads through `Path.read_text` and
  writes each `write()` through `Path.append_text`. Any other mode raises
  `PermissionError`.

Every other OS call raises `PermissionError`, and so does a path that is not
an app file. Without the `files` grant every file call raises
`PermissionError`. The conformance host records both refusals, as
`files: not granted` and `files: <path> is not an app file`.

## Components beyond the basic catalog

- **FileUpload**, in an app granted files, stores the user's UTF-8 text file
  (at most 64 KiB) under its name with each character outside letters,
  digits, `.`, `_` and `-` made `_`, replacing a file of that name. It writes
  the stored name to its `value` path and sends its action.
- **FileDownload** saves the file named by `file`.
- **Chart** draws the list of objects its `data` binds, one point each:
  `kind` is `line`, `bar`, `area`, `scatter` or `pie`, `x` names each point's
  x value or a pie slice's label, and `y` the values drawn, one series each
  (a pie takes one). A value is a number or a string that parses as one, and
  anything else is missing.

```json
{"id": "weights", "component": "Chart", "kind": "line",
 "data": {"@path": "/points"}, "x": "day", "y": ["kg"]}
```

- **Map** draws a marker for each place in the list its `data` binds. A
  place is an object whose `lat` and `lng` are coordinates within -90..90
  and -180..180. A coordinate is a finite number, or a string matching
  ` *[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)? *` (ASCII digits
  and spaces only) as that number. Other items are left out. A marker's
  `index` is its place's position in the list, counting the items left out.
  A place's `label`, a string or a number, shows as text when its marker is
  clicked. The view fits the markers: the world for none, the street around
  one, all of several.
- A Map with `value` and `action`, which come together, takes clicks. A click
  on the map writes `{"lat": ..., "lng": ...}` to `value`'s path, rounded to
  6 decimals with a tie away from zero and `-0` written as `0`. A click on a
  marker writes `{"lat": ..., "lng": ..., "index": ...}` with the place's own
  coordinates. Each click then sends the action once, its context resolved
  after the write.
- A Map loads its tiles from `tile.openstreetmap.org` with no grant. A tile
  request shows the tile server the area on screen, and nothing else of the
  app.

```json
{"id": "places", "component": "Map", "data": {"@path": "/places"},
 "value": {"@path": "/picked"}, "action": {"event": {"name": "pick"}}}
```

## Validation

A target refuses an app before running it when its A2UI fails strict
validation, a component is placed more than once, an action has no handler,
a handler or hook does not load in Monty, an origin or file name is
malformed, a file component appears without the files grant, or a chart's
or a map's props are wrong. `validation_errors()` in `haiku/love/app.py` and
`validationErrors()` in `frontend/lib/app.ts` implement the same checks.

## Scripts

A script, an eval case's or the chat agent's, is a list of steps a target
takes on the rendered surface:

- `{"fill": "/draft", "value": "milk"}` writes the value through the input
  bound to that path.
- `{"press": "add", "item": 1, "within": "Modal", "disabled": false}` presses
  a Button that sends that action. `item`, `within` and `disabled` are
  optional.
- `{"upload": "/file", "name": "notes.txt", "content": "..."}` stores a file
  through the FileUpload bound to that path and sends its action.
- `{"pick": "/picked", "lat": 37.97, "lng": 23.72}` clicks the Map bound to
  that path at that place, rounded as a click is, and
  `{"pick": "/picked", "index": 0}` clicks the marker of the place at that
  index. A pick gives `lat` and `lng`, or `index`, never both.

## Conformance

`tests/apps/` holds hand-written apps, each with a script of fills, presses,
uploads and picks, a fixture for the host functions, and the expected state and
files. `evals/reference/` holds one app per eval case in `evals/cases.yaml`,
with its script and expected state. A target that plays every one of them to
the expected result conforms. `frontend/lib/play.test.ts` does this for the
browser.
