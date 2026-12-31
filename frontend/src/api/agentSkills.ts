import type { LearnedSkill, MemoryOwner } from './agent'
import { agentQueryKeys } from './agent'
import { webClient } from './client'

const AGENT_API_BASE = '/agent/api'

/** Where a skill comes from: shipped with OpenAlgo, or uploaded by the trader. */
export type SkillSource = 'builtin' | 'uploaded'

/** One skill as a bot's Skills settings show it. */
export interface SkillSwitch {
  name: string
  title: string
  description: string
  source: SkillSource
  /** On for this bot. Every skill starts off. */
  on: boolean
  /** About how many tokens it adds to every message while on. */
  tokens: number
  /** False when its files cannot be read; it cannot be turned on until fixed. */
  readable: boolean
  surfaces: string[]
  /** Toolkits it brings while on. Never the order tools. */
  toolkits: string[]
  revision?: number
  uploaded_at?: string
  size?: number
  sha256?: string
  paths?: string[]
}

export interface SkillListing {
  skills: SkillSwitch[]
  /** What the first skill on adds: the section's lead and the two skill tools. */
  base_tokens: number
  /** What every message carries for this bot's skills now. */
  tokens_on: number
}

/** An uploaded skill with the text of each file. */
export interface UploadedSkill {
  name: string
  description: string
  sha256: string
  size: number
  revision: number
  uploaded_at: string
  paths: string[]
  files: Record<string, string>
  /** After an upload or replace: the text differs from what was there. */
  changed?: boolean
}

export const skillQueryKeys = {
  switches: (owner: MemoryOwner) => [...agentQueryKeys.bots(), 'skills-on', owner] as const,
  uploaded: (name: string) => [...agentQueryKeys.all, 'uploaded-skill', name] as const,
}

export async function getSkillSwitches(owner: MemoryOwner): Promise<SkillListing> {
  const response = await webClient.get<{ data: SkillListing }>(
    `${AGENT_API_BASE}/bots/${owner}/skills-on`
  )
  return response.data.data
}

/** Turn on exactly `names` for the bot. Returns the listing as it now is. */
export async function setSkillsOn(owner: MemoryOwner, names: string[]): Promise<SkillListing> {
  const response = await webClient.put<{ data: SkillListing }>(
    `${AGENT_API_BASE}/bots/${owner}/skills-on`,
    { skills: names }
  )
  return response.data.data
}

const PACK_HEADERS = { 'Content-Type': 'application/octet-stream' }

/** Upload a .zip of a skill folder, or its SKILL.md. It arrives off for every bot. */
export async function uploadSkill(file: File): Promise<UploadedSkill> {
  const response = await webClient.post<{ data: UploadedSkill }>(
    `${AGENT_API_BASE}/skills/uploaded`,
    file,
    { headers: PACK_HEADERS, params: { file: file.name } }
  )
  return response.data.data
}

/** Replace an uploaded skill; every bot keeps its switch. */
export async function replaceSkill(name: string, file: File): Promise<UploadedSkill> {
  const response = await webClient.put<{ data: UploadedSkill }>(
    `${AGENT_API_BASE}/skills/uploaded/${encodeURIComponent(name)}`,
    file,
    { headers: PACK_HEADERS, params: { file: file.name } }
  )
  return response.data.data
}

export async function getUploadedSkill(name: string): Promise<UploadedSkill> {
  const response = await webClient.get<{ data: UploadedSkill }>(
    `${AGENT_API_BASE}/skills/uploaded/${encodeURIComponent(name)}`
  )
  return response.data.data
}

/** The address an uploaded skill downloads from, as a zip. */
export function skillDownloadPath(name: string): string {
  return `${AGENT_API_BASE}/skills/uploaded/${encodeURIComponent(name)}/download`
}

/** Delete an uploaded skill; it goes off for every bot. */
export async function deleteUploadedSkill(name: string): Promise<void> {
  await webClient.delete(`${AGENT_API_BASE}/skills/uploaded/${encodeURIComponent(name)}`)
}

/** Turn one of a bot's learned skills on or off. Returns its learned skills. */
export async function switchLearnedSkill(
  owner: MemoryOwner,
  name: string,
  enabled: boolean
): Promise<LearnedSkill[]> {
  const response = await webClient.patch<{ data: LearnedSkill[] }>(
    `${AGENT_API_BASE}/bots/${owner}/skills/${encodeURIComponent(name)}`,
    { enabled }
  )
  return response.data.data
}
