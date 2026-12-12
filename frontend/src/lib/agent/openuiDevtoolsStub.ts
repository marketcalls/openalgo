/**
 * Stands in for `@openuidev/devtools`.
 *
 * `@openuidev/react-lang` 1.3.0 mounts its devtools widget whenever
 * `NODE_ENV` is `development`, and that widget loads a script from
 * cdn.jsdelivr.net into the page. The Vite and Vitest configs alias the
 * package here, so a view never loads remote code or reaches a third party,
 * in development as in production.
 */

export function OpenUIDevtools(): null {
  return null
}

export function mountOpenUIDevtoolsFromCdn(): () => void {
  return () => undefined
}
