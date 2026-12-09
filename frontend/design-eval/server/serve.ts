import { createReadStream, existsSync, statSync } from 'node:fs'
import { createServer } from 'node:http'
import { dirname, extname, join, normalize, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..', '.build')
const port = Number(process.env.DESIGN_EVAL_PORT ?? 4317)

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

/** A path inside the build folder, or undefined when the request climbs out of it. */
function inside(urlPath: string): string | undefined {
  const target = normalize(join(root, decodeURIComponent(urlPath)))
  return target === root || target.startsWith(root + sep) ? target : undefined
}

if (!existsSync(join(root, 'index.html'))) {
  process.stderr.write(`No build at ${root}. Run npm run design:build first.\n`)
  process.exit(1)
}

const server = createServer((request, response) => {
  const url = new URL(request.url ?? '/', `http://127.0.0.1:${port}`)
  const file = inside(url.pathname)
  if (file && existsSync(file) && statSync(file).isFile()) {
    response.writeHead(200, { 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' })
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

server.listen(port, '127.0.0.1', () => {
  process.stdout.write(`design build served at http://127.0.0.1:${port}\n`)
})
