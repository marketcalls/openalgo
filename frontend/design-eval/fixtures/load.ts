import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Fixtures, FixtureSet, PageState, Session } from './responder.ts'

const here = dirname(fileURLToPath(import.meta.url))

const readJson = <T>(name: string): T => JSON.parse(readFileSync(join(here, name), 'utf-8')) as T

/** How one route is rendered: its concrete URL, who is signed in, and which reads its states change. */
export interface RoutePlan {
  url?: string
  session?: Session
  key?: boolean
  dataKeys?: string[]
  minRows?: number
  states?: PageState[]
  baseline?: boolean
}

export interface RouteTable {
  params: Record<string, string>
  routes: Record<string, RoutePlan>
}

/** Every endpoint fixture, the key pages' realistic data laid over the defaults that keep each route rendering. */
export function loadFixtures(): FixtureSet {
  const sessions = readJson<Pick<FixtureSet, 'sessions' | 'errorBody'>>('sessions.json')
  const endpoints: Fixtures = {
    ...readJson<Fixtures>('api.json'),
    ...readJson<Fixtures>('key-pages.json'),
  }
  return { ...sessions, endpoints }
}

export function loadRouteTable(): RouteTable {
  return readJson<RouteTable>('routes.json')
}
