/**
 * A connector view's page and its calls, through `blueprints/agent_apps.py`.
 *
 * The page comes back as JSON and is written into the view's sandboxed frame
 * by the chat; it is never loaded as a page of OpenAlgo's own.
 */

import axios from 'axios'
import { webClient } from './client'

const APPS_BASE = '/agent/api/apps'

/** A kept view page, as the chat writes it into the frame. */
export interface ViewPage {
  server: string
  uri: string
  html: string
  /** Hosts the page declared it talks to, as the connector sent them. */
  connect_domains: string[]
  /** Hosts the page declared it loads from, as the connector sent them. */
  resource_domains: string[]
  /** The page asked for a border round it. */
  border: boolean
  /** The connector runs on this computer, so its loopback hosts are kept. */
  loopback: boolean
}

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

export function readViewPage(value: unknown): ViewPage | null {
  const raw = record(value)
  if (typeof raw.html !== 'string' || typeof raw.server !== 'string') return null
  return {
    server: raw.server,
    uri: typeof raw.uri === 'string' ? raw.uri : '',
    html: raw.html,
    connect_domains: strings(raw.connect_domains),
    resource_domains: strings(raw.resource_domains),
    border: raw.border !== false,
    loopback: raw.loopback === true,
  }
}

export class ViewPageError extends Error {
  readonly missing: boolean

  constructor(message: string, missing: boolean) {
    super(message)
    this.missing = missing
  }
}

function messageOf(data: unknown, fallback: string): string {
  const text = record(data).message
  return typeof text === 'string' && text ? text : fallback
}

export async function getViewPage(
  conversationId: number,
  page: string,
  signal?: AbortSignal
): Promise<ViewPage> {
  try {
    const response = await webClient.get(`${APPS_BASE}/${conversationId}/${page}`, { signal })
    const read = readViewPage(record(response.data).data)
    if (!read) throw new ViewPageError('This view could not be read.', false)
    return read
  } catch (cause) {
    if (cause instanceof ViewPageError || axios.isCancel(cause)) throw cause
    if (axios.isAxiosError(cause) && cause.response) {
      const missing = cause.response.status === 404
      throw new ViewPageError(
        messageOf(cause.response.data, 'This view could not be loaded.'),
        missing
      )
    }
    throw new ViewPageError('OpenAlgo could not be reached to load this view.', false)
  }
}

export interface ViewRpcRequest {
  page: string
  method: string
  params: Record<string, unknown>
  approved?: boolean
}

export type ViewRpcOutcome =
  | { ok: true; result: unknown }
  | {
      ok: false
      status: number
      code: number
      message: string
      /** Ask first: the call waits for the trader, then is sent again with `approved`. */
      approval?: { tool: string; title: string; arguments: Record<string, unknown> }
    }

export async function callViewRpc(
  conversationId: number,
  request: ViewRpcRequest
): Promise<ViewRpcOutcome> {
  try {
    const response = await webClient.post(`${APPS_BASE}/${conversationId}/rpc`, request)
    return { ok: true, result: record(response.data).data ?? {} }
  } catch (cause) {
    if (!axios.isAxiosError(cause) || !cause.response) {
      return { ok: false, status: 0, code: -32000, message: 'OpenAlgo could not be reached.' }
    }
    const body = record(cause.response.data)
    const code = typeof body.code === 'number' ? body.code : -32000
    const outcome: ViewRpcOutcome = {
      ok: false,
      status: cause.response.status,
      code,
      message: messageOf(body, 'OpenAlgo refused this request from the view.'),
    }
    if (body.needs_approval === true && typeof body.tool === 'string') {
      outcome.approval = {
        tool: body.tool,
        title: typeof body.title === 'string' ? body.title : '',
        arguments: record(body.arguments),
      }
    }
    return outcome
  }
}
