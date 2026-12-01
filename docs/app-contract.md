# The app contract

This page specifies an app exactly. It is for reading or writing an app's
JSON by hand, and for building a target: a program that runs apps, as the
chat's preview and the exported web page do. The README explains the ideas.

## An example

A counter with a button that adds one:

```json
{
  "data": {"count": 0},
  "components": [
    {"id": "root", "component": "Column", "children": ["value", "plus"]},
    {"id": "value", "component": "Text", "text": {"@path": "/count"}},
    {"id": "plus", "component": "Button", "child": "plus_label",
     "action": {"event": {"name": "increment", "context": {"by": 1}}}},
    {"id": "plus_label", "component": "Text", "text": "+"}
  ],
  "handlers": {
    "increment": "def handle(state, event):\n    return {**state, \"count\": state[\"count\"] + event[\"by\"]}\n"
  }
}
```

- `data` is the app's state when it starts.
- `components` is the screen, a flat list of A2UI components. Each has an
  `id`, the screen starts at `root`, and containers name their children by
  id.
- `{"@path": "/count"}` binds a prop to the data. The path is a JSON Pointer
  into the data, so the Text shows the current count. A literal value, such
  as the label's `"+"`, never changes.
- A press on the Button sends the event `increment`. Its `context` is what
  the handler receives as `event`, with each binding replaced by the value at
  its path at the time of the press. Here it is `{"by": 1}`.
- `handlers.increment` defines `handle(state, event)`. `state` is the data,
  and the returned object replaces it. The Text then shows the new count.

## Fields

| Field | Meaning |
| --- | --- |
| `data` | The initial data, a JSON object. |
| `components` | One A2UI surface, rooted at `root`, on the basic catalog with `FileUpload`, `FileDownload`, `Chart` and `Map`. |
| `handlers` | Monty source for each event name. |
| `grants` | The app's permissions: `{"files": bool, "fetch": [origins], "complete": bool}`. Optional, none by default. |
| `files` | Starting files, name to text. Optional. |
| `hooks` | `{"start": source}`, a handler run when the app starts. Optional. |

Unknown fields are refused.

## Handlers

- A handler is Monty source that defines `handle(state, event)`. It returns
  the new data, which must be a JSON object.
- A handler that raises leaves the data as it was. A target shows the error.
- Each handler runs under limits of 2 s of computation and 64 MiB of memory.
  Time spent waiting on a host function does not count against them.
- Monty's standard library includes json, math, re, datetime, collections,
  itertools, csv and pathlib. It has no `io` module, so a handler parses CSV
  with `csv.DictReader(text.splitlines())`.
- A Button with `checks` is disabled while any check fails.
- `hooks.start` is a handler that runs with the event `{}` each time the app
  starts from its initial data, at first load and at each Reset. Its result is
  the data the app starts with. An error in it is reported as `hooks.start`'s.
  A target that resumes from saved data does not run it.

## Permissions and host functions

`grants` decides which host functions exist in the app's handlers. A
function the app is not granted is not defined, so calling it raises
`NameError`. Handlers call host functions like ordinary functions, with no
`await`.

- `fetch(url: str) -> str`, with `fetch` granted, is a GET on one of the
  granted origins. An origin is `scheme://host[:port]` as a browser writes it,
  e.g. `https://api.example.com`. The reply must be text of at most 1 MiB. A
  URL outside the origins raises `PermissionError`.
- `complete(prompt: str) -> str`, with `complete` granted, sends the prompt to
  a model and returns its reply.
- `files: true` gives the handlers the directory `/files`, specified below.

Each call has a time limit: a file call 5 s, a fetch 10 s, a completion 60 s.
A handler gets 90 s in all. A call past its limit raises `TimeoutError` in the
handler.

## Files

An app granted `files` has one flat directory, `/files`. `/files/<name>` is
the app's file `<name>`, and a name matches `[A-Za-z0-9][A-Za-z0-9._-]{0,99}`.
A starting file is there until a write replaces it.

Monty turns every file access, `open()` included, into OS calls for the
target to answer. A target answers these eight:

- `Path.read_text(p)` returns the text. A missing file raises
  `FileNotFoundError`.
- `Path.write_text(p, s)` replaces or creates the file.
- `Path.append_text(p, s)` appends, and creates a missing file.
- Both writes return `len(s)`.
- `Path.iterdir("/files")` returns `/files/<name>` for each file, starting
  files included, sorted. On a file it raises `NotADirectoryError`.
- `Path.exists(p)` and `Path.is_file(p)` are true for a file that exists.
  `Path.is_dir(p)` is false for a file. `/files` exists and is a directory.
- `open(p, mode)` takes `r`, `w` or `a`, which Monty passes in canonical
  form. `r` raises `FileNotFoundError` for a missing file, `w` creates or
  empties the file, and `a` creates a missing file, empty. It returns a
  `MontyFileHandle(p, mode)`. Monty then reads through `Path.read_text` and
  sends each `write()` through `Path.append_text`. Any other mode raises
  `PermissionError`.

Any other OS call raises `PermissionError`, and so does a path outside
`/files/<name>`. Without the `files` grant every file call raises
`PermissionError`. The conformance host records both refusals, as
`files: not granted` and `files: <path> is not an app file`.

## Components beyond the basic catalog

### FileUpload

Needs the `files` grant. The user picks a UTF-8 text file of at most 64 KiB.
The file is stored under its own name, with each character other than
letters, digits, `.`, `_` and `-` replaced by `_`, and replaces a file of that
name. The stored name is written to the `value` path, and then the action is
sent.

### FileDownload

Needs the `files` grant. Saves the app file named by `file` to the user's
computer.

### Chart

Draws the list of objects that `data` binds, one point per object.

```json
{"id": "weights", "component": "Chart", "kind": "line",
 "data": {"@path": "/points"}, "x": "day", "y": ["kg"]}
```

- `kind` is `line`, `bar`, `area`, `scatter` or `pie`.
- `x` is the key of each point's x value, or of a pie slice's label.
- `y` lists the keys of the values drawn, one series each. A pie takes one.
- A value is a number, or a string that parses as one. Any other value is
  missing: a gap in a line, a slice left out of a pie.

### Map

Draws a marker for each place in the list that `data` binds, on
OpenStreetMap tiles.

```json
{"id": "places", "component": "Map", "data": {"@path": "/places"},
 "value": {"@path": "/picked"}, "action": {"event": {"name": "pick"}}}
```

- A place is an object with `lat` in -90..90 and `lng` in -180..180. Each is
  a finite number, or a string of ASCII digits and spaces matching
  ` *[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)? *`. Other items get
  no marker.
- A marker's `index` is its place's position in the list, with items that
  have no marker still counted.
- A place's `label`, a string or a number, shows when its marker is clicked.
- The view fits the markers: the whole world for none, the streets around
  one, all of them for several.
- `value` and `action` come together, and with them the Map takes clicks. A
  click on the map writes `{"lat": ..., "lng": ...}` to `value`'s path,
  rounded to 6 decimals with a tie away from zero and `-0` written as `0`. A
  click on a marker writes `{"lat": ..., "lng": ..., "index": ...}` with its
  place's own coordinates. Each click then sends the action once, with its
  context resolved after the write. A handler tells the two apart with
  `"index" in event["at"]` when the context binds `at` to `value`'s path.
- Tiles load from `tile.openstreetmap.org` with no grant. The tile requests
  show the tile server the area on screen and nothing else of the app.

## Validation

A target refuses to run an app when:

- its A2UI fails strict validation,
- a component is placed more than once,
- an action has no handler,
- a handler or hook does not load in Monty,
- an origin or a file name is malformed,
- a file component appears without the `files` grant,
- a Chart's or a Map's props are wrong.

`validation_errors()` in `haiku/love/app.py` and `validationErrors()` in
`frontend/lib/app.ts` implement the same checks.

## Scripts

A script is a list of steps taken on the rendered app, as a user would take
them. The eval plays one on each built app, and the chat agent sends them to
use the app in the user's preview.

- `{"fill": "/draft", "value": "milk"}` types the value into the input bound
  to `/draft`.
- `{"press": "add"}` presses the first Button that sends `add`, in screen
  order. `"item": 2` presses the third, and a negative `item` counts from the
  end. `"within": "Modal"` counts only the Buttons inside a Modal.
  `"disabled": true` expects the Button to be disabled and presses nothing.
- `{"upload": "/file", "name": "notes.txt", "content": "..."}` uploads a file
  through the FileUpload bound to `/file`.
- `{"pick": "/picked", "lat": 37.97, "lng": 23.72}` clicks the Map bound to
  `/picked` at that place, rounded as a click is.
  `{"pick": "/picked", "index": 0}` clicks the marker of the place at index 0.
  A pick gives `lat` and `lng`, or `index`, never both.

## Conformance

`tests/apps/` holds hand-written apps, each with a script, a fixture for the
host functions, and the data and files expected after it. `evals/reference/`
holds one app per eval case, with the case's script and expected data. A
target that plays all of them to the expected result conforms.
`frontend/lib/play.test.ts` checks the browser this way.
