import { describe, expect, it } from 'vitest'
import { readJsonReply } from './jsonReply'

const reply = (status: number, body: string) =>
  new Response(body, { status, headers: { 'Content-Type': 'application/json' } })

describe('readJsonReply', () => {
  it('returns the body of a successful reply untouched', async () => {
    const body = { status: 'success', data: [1, 2] }
    await expect(readJsonReply(reply(200, JSON.stringify(body)))).resolves.toEqual(body)
  })

  it('keeps the server message of a refused request', async () => {
    const data = await readJsonReply(reply(400, '{"status":"error","message":"Symbol not found"}'))
    expect(data).toEqual({ status: 'error', message: 'Symbol not found' })
  })

  it('never lets a failed status pass for a success', async () => {
    const data = await readJsonReply(reply(500, '{"status":"success","data":[]}'))
    expect(data.status).toBe('error')
    expect(data.data).toEqual([])
  })

  it('marks a failed reply whose body is not an object as an error', async () => {
    await expect(readJsonReply(reply(502, '"Bad gateway"'))).resolves.toEqual({ status: 'error' })
    await expect(readJsonReply(reply(500, '[1]'))).resolves.toEqual({ status: 'error' })
  })

  it('throws for a body that is not JSON, as response.json() does', async () => {
    await expect(readJsonReply(reply(502, '<html>Bad gateway</html>'))).rejects.toThrow()
    await expect(readJsonReply(reply(200, 'not json'))).rejects.toThrow()
  })
})
