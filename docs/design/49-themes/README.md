# 49 - Themes And App Mode

## State

`frontend/src/stores/themeStore.ts` is a persisted Zustand store with five related values:

| Value | Options | Purpose |
|---|---|---|
| `mode` | `light`, `dark` | User preference in live mode |
| `color` | `magenta` (default), `violet`, `ink` | Accent theme |
| `nav` | `rail` (default), `top` | Side rail or top bar on desktop and tablet; phones always use the bottom bar |
| `railExpanded` | `null` (default), `true`, `false` | The side rail open or folded as the trader last left it; `null` follows the screen width, and pages that want the width (the agent, Historify charts) start it folded |
| `appMode` | `live`, `analyzer` | Backend trading mode reflected in UI |

The store persists under `openalgo-theme` at version 1. Its migration maps an older accent name to the nearest current one (violet stays violet, the greys become ink, any other becomes magenta) and gives a store saved before navigation styles existed the side rail. Rehydration applies the `.dark` class, `.analyzer` class, and `data-theme` attribute to the document root.

## Mode Rules

Live mode permits light/dark and accent changes. Analyzer mode applies its dedicated analyzer theme and suppresses user theme/accent mutations until the app returns to live mode. The navigation style and the rail's fold are layout, not colour, so they can be changed in either mode. Backend mode is synchronized from `/auth/analyzer-mode`; toggles use a CSRF token and `/auth/analyzer-toggle`.

Mode-change listeners allow data-heavy pages to refetch or reset state when moving between live and analyzer sources.

## CSS

`frontend/src/index.css` defines Tailwind variables, light/dark tokens, analyzer/sandbox overrides, and accent selectors. The frontend does not use DaisyUI or a separate Tailwind configuration file.

## Controls

Theme and app-mode controls are rendered by `frontend/src/components/layout/AccountControls.tsx`, which the app's top bar and the charting terminal's toolbar share; on phones the same handlers appear as rows of the menu sheet (`AccountModeActions`). Accent and navigation style are chosen on Profile's Theme tab. Lucide icons and accessible labels describe light/dark actions. Accent choices set the store's `color` value rather than loading a separate stylesheet.

## Invariants

- Persist visual state across logout for continuity, but resynchronize trading app mode after authentication.
- Never let a client-only color choice change backend analyzer/live behavior.
- Analyzer/live toggle failures must leave the last confirmed app mode intact.
- New accent names require both the TypeScript union and CSS variables/selectors.

## Key Files

| File | Purpose |
|---|---|
| `frontend/src/stores/themeStore.ts` | Persisted state and backend mode sync |
| `frontend/src/components/layout/AccountControls.tsx` | Mode and theme controls |
| `frontend/src/components/layout/AppChrome.tsx` | Picks the side rail or the top bar from `nav` |
| `frontend/src/pages/Profile.tsx` | Accent and navigation style choices |
| `frontend/src/index.css` | Theme, accent, and mode variables |
