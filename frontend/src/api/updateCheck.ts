// A newer OpenAlgo release, for the badge in the header.
//
// Reads the session-authenticated GET /updates/status, which answers from the
// server's last check and never reaches GitHub itself. Anything but the shape
// below reads as no update: OpenAlgo Desktop serves no such route, and a
// release page or guide outside OpenAlgo's own is never linked.

import { webClient } from './client'

const RELEASES_PAGE = 'https://github.com/marketcalls/openalgo/releases'
const DOCS_SITE = 'https://docs.openalgo.in/'

/** One step of an update: what to do, and the commands it runs, one per line. */
export interface UpdateStep {
  text: string
  commands: string[]
}

/** The newer release, with how to update this install. */
export interface AvailableUpdate {
  /** The newer version, such as 2.0.4.3. */
  version: string
  /** The release's name on GitHub. */
  name: string
  /** When it was published (ISO 8601), or '' when unknown. */
  published_at: string
  /** The release page on GitHub. */
  url: string
  /** The first few points of the release notes, as plain text. */
  highlights: string[]
  /** How this copy of OpenAlgo was installed. */
  install: { kind: string; label: string }
  steps: UpdateStep[]
  /** The upgrade guide on the documentation site. */
  guide_url: string
}

export interface UpdateStatus {
  /** False when OPENALGO_UPDATE_CHECK turns the check off. */
  enabled: boolean
  /** The version this install runs. */
  current_version: string
  /** The newer release, or null when there is none or nothing is known yet. */
  update: AvailableUpdate | null
}

export const UPDATE_STATUS_KEY = ['update-status'] as const

type Fields = Record<string, unknown>

const isFields = (value: unknown): value is Fields =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const isText = (value: unknown): value is string => typeof value === 'string'
const isTextList = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every(isText)
const isStep = (value: unknown): value is UpdateStep =>
  isFields(value) && isText(value.text) && isTextList(value.commands)

function readUpdate(value: unknown): AvailableUpdate | null {
  if (!isFields(value)) return null
  const { version, name, published_at, url, highlights, install, steps, guide_url } = value
  if (
    !isText(version) ||
    !version ||
    !isText(name) ||
    !isText(published_at) ||
    !isText(url) ||
    !url.startsWith(`${RELEASES_PAGE}/`) ||
    !isTextList(highlights) ||
    !isFields(install) ||
    !isText(install.kind) ||
    !isText(install.label) ||
    !Array.isArray(steps) ||
    !steps.every(isStep) ||
    !isText(guide_url) ||
    !guide_url.startsWith(DOCS_SITE)
  ) {
    return null
  }
  return {
    version,
    name,
    published_at,
    url,
    highlights: [...new Set(highlights)],
    install: { kind: install.kind, label: install.label },
    steps,
    guide_url,
  }
}

/** The status from the server's reply, or null for any reply in another shape. */
export function readUpdateStatus(reply: unknown): UpdateStatus | null {
  if (!isFields(reply) || reply.status !== 'success' || !isFields(reply.data)) return null
  const { enabled, current_version, update } = reply.data
  if (typeof enabled !== 'boolean' || !isText(current_version)) return null
  return { enabled, current_version, update: enabled ? readUpdate(update) : null }
}

export async function getUpdateStatus(): Promise<UpdateStatus | null> {
  const response = await webClient.get<unknown>('/updates/status')
  return readUpdateStatus(response.data)
}
