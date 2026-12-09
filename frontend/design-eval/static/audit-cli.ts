import { writeAudit } from './audit.ts'

const { files, routes, totals } = writeAudit(process.argv[2])
process.stdout.write(`${JSON.stringify({ files, routes, totals }, null, 2)}\n`)
