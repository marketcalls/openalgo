/**
 * The sign-in link, if it is safe to show: https, no credentials or port in
 * it, and a host on the engine's allowlist or a subdomain of one. The server
 * applies the same rule; this is the second check before anything becomes a
 * link on screen.
 */
export function allowedSignInLink(value: string | null, hosts: readonly string[]): URL | null {
  if (!value) return null
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  if (url.protocol !== 'https:' || url.username || url.password || url.port || url.hash) return null
  const host = url.hostname.toLowerCase()
  const allowed = hosts.some((entry) => {
    const suffix = entry.trim().toLowerCase()
    return suffix !== '' && (host === suffix || host.endsWith(`.${suffix}`))
  })
  return allowed ? url : null
}

/** Whole seconds until `expiresAt` (unix seconds), floored at zero; null when there is no deadline. */
export function secondsLeft(expiresAt: number | null, now: number): number | null {
  if (typeof expiresAt !== 'number' || !Number.isFinite(expiresAt)) return null
  return Math.max(0, Math.round((expiresAt * 1000 - now) / 1000))
}

/** Whole seconds as `m:ss`. */
export function formatCountdown(seconds: number): string {
  const minutes = Math.floor(seconds / 60)
  return `${minutes}:${String(seconds % 60).padStart(2, '0')}`
}
