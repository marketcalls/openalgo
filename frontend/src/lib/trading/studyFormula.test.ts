import { expect, it, vi } from 'vitest'
import { compileSource, kindOf, saveScript } from './openscriptFiles'
import { formulaStarter, studySource } from './studyFormula'

it('compiles a moving average with an input and colored plot', async () => {
  const source = formulaStarter('My average')
  expect(await kindOf(source)).toBe('study')
  const result = await compileSource('average.oscript', source)
  expect(result.ok).toBe(true)
  expect(result.program).toBeTruthy()
  expect(studySource(source.replaceAll('\n', '\r\n'))).toBe(studySource(source))
})
it('rejects browser code and strategy declarations', async () => {
  for (const text of [
    formulaStarter('a') + 'fetch("/");',
    formulaStarter('a').replace('study(', 'strategy('),
  ]) {
    expect((await compileSource('a.oscript', text)).ok).toBe(false)
  }
})
it('keeps the original formula without pairing it with a different source hash', async () => {
  const source = formulaStarter('Example')
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ csrf_token: 'demo' }))
    .mockResolvedValueOnce(Response.json({ program: false }))
  vi.stubGlobal('fetch', fetchMock)
  try {
    await saveScript('example.oscript', source)
    expect(JSON.parse(fetchMock.mock.calls.at(-1)?.[1].body)).toEqual({ source, program: null })
  } finally {
    vi.unstubAllGlobals()
  }
})
