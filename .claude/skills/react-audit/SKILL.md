---
name: react-audit
description: Run React Doctor on frontend changes and fix what it finds, the OpenAlgo way. Use after any change under frontend/src (components, hooks, pages, lib), before committing frontend work, when the frontend-react-doctor CI job fails, when asked to "run react doctor" or clean up React findings, and when bumping the pinned React Doctor version. Covers which findings block, how to fix the patterns this codebase hits, and how to mark a false positive.
---

# React audit (React Doctor)

React Doctor catches React code that compiles and passes its tests but
misbehaves at runtime: a ref written during render, an effect that leaves a
socket or timer behind, a failed reply read as a success, a list keyed so that
rows swap their state. The typecheck, Biome and vitest do not see these.

The `frontend-react-doctor` CI job fails on **any Bugs or Security finding,
error or warning**. Performance, Accessibility and Maintainability findings,
errors included, are advisory: `surfaces.ciFailure.excludeCategories` in
`frontend/doctor.config.json` takes them out of the CI gate before severity is
counted. In December 2026 the project was brought to zero Bugs, Security and
error findings, so any new one is yours, and the local check below keeps
errors at zero in every category, which is stricter than CI.

## Commands

The version is pinned once, in the `doctor` script of `frontend/package.json`,
with the score upload and the dependency lookup switched off. Always go through
it, never `npx react-doctor@latest`.

```bash
cd frontend
npm run doctor -- --verbose src/pages/Foo.tsx src/hooks/useBar.ts   # the files you changed
npm run doctor -- --blocking warning --verbose                      # exactly what CI runs
npm run doctor -- --json --json-out /tmp/rd.json                     # for a script
```

Scan the files you changed. A full scan is for a cleanup or a version bump.

## Each finding ends one of two ways

- **Fixed**: the failure is real; fix the root cause with the smallest change
  that keeps behaviour, interfaces and the trader-facing text.
- **Rejected**: the rule's failure condition provably does not hold. Put a
  suppression directly above the line React Doctor reports (read the line from
  the scan: for `exhaustive-deps` it is often the dependency array, not the
  hook):

  ```ts
  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no stale reply can land
  ```

  In JSX: `{/* react-doctor-disable-next-line react-doctor/<rule> -- <reason> */}`.
  The reason names the code that makes it safe. "False positive" alone is not a
  reason. Never suppress a real failure, and never turn a rule off in config.

**A Biome ignore and a React Doctor suppression on the same line of code**
cannot be stacked: Biome stops honouring its ignore once another comment sits
between it and the hook. Put both on one line; both tools read it:

```ts
// biome-ignore lint/correctness/useExhaustiveDependencies: <why> // react-doctor-disable-next-line react-doctor/exhaustive-deps -- <why>
```

## The patterns this codebase uses

**A ref that holds the latest prop or state** for a callback that outlives a
render (a chart, a socket, a window listener): never `ref.current = value` in
the component body. React can render and throw the result away, and the write
leaks a value that never reached the screen. Write it in an insertion effect,
which runs after the commit and before every other effect:

```ts
const onPickRef = useRef(onPick)
useInsertionEffect(() => {
  onPickRef.current = onPick
})
```

Do not wrap this in a custom hook: React Doctor cannot tell that a ref returned
by one is stable, and asks for it in every dependency array. Lazy initialisation
(`if (ref.current === null) ref.current = create()`) is allowed as it is.

**A reply from OpenAlgo's own API**: read it with `readJsonReply(response)` from
`@/lib/jsonReply`, not `response.json()`. The server explains a failure in the
body (`{ status: 'error', message }`) and pages show that message; the helper
keeps it and marks any failed HTTP status `status: 'error'`, so a page waiting
for `status === 'success'` takes its failure path. Code that uses fields
without checking `status` must check it. Get the CSRF token from
`fetchCSRFToken` in `@/api/client` (it throws on a failed reply); do not copy it
into a page.

**A connection opened after an await** (a WebSocket after fetching its URL):
check a mounted ref after the awaits, and store the handle the moment it exists,
so the unmount cleanup can always close it:

```ts
if (!mountedRef.current) return
socketRef.current = new WebSocket(url)
const socket = socketRef.current
```

A close handler that reconnects checks the mounted ref too, or it reconnects a
page that has gone.

**A timer started by an event**, not by the effect: keep the handles in a Set
and clear them when the component unmounts (`useOrderEventRefresh`).

**An effect that fetches and has dependencies that change**: a stale reply can
land after a newer one. Guard it with a `cancelled` flag the cleanup sets, or an
AbortController. New server state belongs in TanStack Query (`useQuery`). A
mount-only fetch (`[]`) has no race and may be suppressed with that reason.

**State that follows a prop** (a dialog that resets its form when opened):
derive it during render when you can. Otherwise use React's guarded render
update, not an effect, which paints the previous form for a frame:

```ts
const [seenFor, setSeenFor] = useState(open)
if (!Object.is(open, seenFor)) {
  setSeenFor(open)
  if (open) resetForm()
}
```

Compare with `Object.is`, as effect dependencies are, so a NaN does not count as
a change. Every value compared must keep its identity between renders (a
primitive, a memo, state, a `useCallback`): an object built inline is new every
render, the condition never settles, and React stops with "Too many
re-renders".

**List keys**: key a row by its own id, without the index. When an id can
repeat (a partial fill reports its order id again), use `keyedRows` or
`rowKeyMap` from `@/lib/rowKeys`, which number only the repeats. A row that
holds input state and can be removed needs a stable id of its own: an index key
moves the typed value onto the next row. Where position is the identity
(market depth levels: best bid, then the next), keep the index and suppress
with that reason, because keying by price remounts every row on each tick.

**A callback used only inside an effect's handlers** (`onClose` from an Escape
listener): `useEffectEvent` (React 19.2), so the listener does not re-attach
when the parent passes a new function.

## Server state, saves and stale replies

React Doctor does not see these; the review bots do, often.

- **Server state is loading, error or a value.** Never collapse `null` or
  `undefined` into `true` or `false` to enable a control, gate a step or
  choose a message.
- **Derive from server data rather than copying it into `useState` once.** A
  selection is reset only when it is empty or no longer valid.
- **Drop a stale reply.** Tag async work with what it started for (the symbol,
  the conversation, a request id) and ignore its result when that has changed.
- **One object's saves run in order.** Settings that autosave, or a save that
  sends a whole replacement, share a TanStack Query mutation `scope: { id }`
  per object, so an older request can never land after a newer one.
- **A failure shows where it happened.** A save on a sub-page shows its error
  on that page; a dialog shows its own failure inside the dialog, because Radix
  hides the rest of the page from screen readers. Results and errors clear
  when the inputs that produced them change.
- **Socket handlers read toggles through a ref**, and a page that relies on
  pushed events reads its queries again on every socket `connect` (the first
  one included), not only on the manager's `reconnect`.

## Before you call it done

1. `npm run doctor -- --verbose <your files>`: no error and no Bugs or Security
   finding (stricter than CI, which ignores a Performance, Accessibility or
   Maintainability error).
2. `npm run lint` and `npx tsc -b`: nothing new.
3. The tests next to or importing what you changed. A `fetch` mock without
   `ok` is not a real `Response`: add `ok: true` and a `status` rather than
   weakening the code.
4. A render-time state update you added has been seen settling: a test that
   renders it, or the page in a browser.

On a Windows checkout the files are CRLF, and `biome check` reports every line
of one as misformatted. To format, pipe the file with LF line endings through
`biome check --write --linter-enabled=false --stdin-file-path=<path>` and write
the result back with CRLF.

## Bumping React Doctor

A new version adds and changes rules, so the bump is one deliberate change, as
for openalgo-charts:

1. Change the version in the `doctor` script of `frontend/package.json`.
2. `npm run doctor -- --blocking warning --verbose` on the whole project.
3. Fix or reject every new error and Bugs or Security finding in the same pull
   request, and update this skill where a rule's advice changed.
4. Read the release notes for changed suppression syntax or config keys; the
   comment format above and `doctor.config.json` depend on them.
