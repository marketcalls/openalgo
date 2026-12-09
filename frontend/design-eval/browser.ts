import { existsSync, readdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { chromium } from '@playwright/test'

/** Where Playwright keeps its browsers on this platform, unless PLAYWRIGHT_BROWSERS_PATH moves them. */
function browsersFolder(): string {
  if (process.env.PLAYWRIGHT_BROWSERS_PATH) return process.env.PLAYWRIGHT_BROWSERS_PATH
  if (process.platform === 'win32') {
    return join(process.env.LOCALAPPDATA ?? join(homedir(), 'AppData', 'Local'), 'ms-playwright')
  }
  if (process.platform === 'darwin') return join(homedir(), 'Library', 'Caches', 'ms-playwright')
  return join(homedir(), '.cache', 'ms-playwright')
}

const SHELL_BINARY: Record<string, string[]> = {
  win32: ['chrome-headless-shell-win64', 'chrome-headless-shell.exe'],
  linux: ['chrome-headless-shell-linux64', 'chrome-headless-shell'],
  darwin: ['chrome-headless-shell-mac-arm64', 'chrome-headless-shell'],
}

/**
 * The Chromium the suite launches, never downloaded: DESIGN_EVAL_CHROMIUM when
 * set, else the build this Playwright expects, else the newest headless shell
 * already installed. Playwright 1.58 expects Chromium 1208 and refuses to
 * start when only another build (such as 1228) is installed, although that
 * build runs these pages the same.
 */
export function chromiumExecutable(): string | undefined {
  const pinned = process.env.DESIGN_EVAL_CHROMIUM
  if (pinned) return pinned
  if (existsSync(chromium.executablePath())) return undefined
  const folder = browsersFolder()
  if (!existsSync(folder)) return undefined
  const parts = SHELL_BINARY[process.platform]
  if (!parts) return undefined
  const builds = readdirSync(folder)
    .filter((name) => /^chromium_headless_shell-\d+$/.test(name))
    .sort((a, b) => Number(b.split('-')[1]) - Number(a.split('-')[1]))
  for (const build of builds) {
    const candidate = join(folder, build, ...parts)
    if (existsSync(candidate)) return candidate
  }
  return undefined
}
