import { createReadStream, existsSync, statSync } from 'node:fs'
import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { dirname, extname, join, normalize, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

export const BUILD_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '.build')

const TYPES: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.wasm': 'application/wasm',
  '.mp3': 'audio/mpeg',
  '.wav': 'audio/wav',
  '.webmanifest': 'application/manifest+json',
}

export interface BuildServer {
  origin: string
  port: number
  close: () => Promise<void>
}

/** The file a URL path names inside the build, or undefined when it is not one or climbs out. */
export function buildFile(root: string, urlPath: string): string | undefined {
  let decoded: string
  try {
    decoded = decodeURIComponent(urlPath)
  } catch {
    return undefined
  }
  const target = normalize(join(root, decoded))
  if (target !== root && !target.startsWith(root + sep)) return undefined
  return existsSync(target) && statSync(target).isFile() ? target : undefined
}

/**
 * Serves the suite's own build on 127.0.0.1 at a port the system picks.
 *
 * Build files are served as they are; any other GET without an extension is a
 * page route and gets index.html. Everything else is a data request, which
 * the suite answers itself in the browser, so it is refused here.
 */
export function startBuildServer(root: string = BUILD_ROOT): Promise<BuildServer> {
  if (!existsSync(join(root, 'index.html'))) {
    return Promise.reject(new Error(`No build at ${root}. Run npm run design:build first.`))
  }
  const server: Server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://127.0.0.1')
    const file = buildFile(root, url.pathname)
    if (file) {
      response.writeHead(200, {
        'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream',
      })
      createReadStream(file).pipe(response)
      return
    }
    if (extname(url.pathname) !== '' || request.method !== 'GET') {
      response.writeHead(404, { 'Content-Type': 'text/plain' })
      response.end('Not part of the build. The design suite answers data requests itself.')
      return
    }
    response.writeHead(200, { 'Content-Type': TYPES['.html'] })
    createReadStream(join(root, 'index.html')).pipe(response)
  })
  return new Promise((resolveServer, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address() as AddressInfo
      resolveServer({
        origin: `http://127.0.0.1:${port}`,
        port,
        close: () =>
          new Promise((done) => {
            server.close(() => done())
            server.closeAllConnections()
          }),
      })
    })
  })
}
