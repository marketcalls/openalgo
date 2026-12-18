import { describe, expect, it } from 'vitest'
import { composerCommand } from './composerCommands'

describe('composerCommand', () => {
  it('reads the bare words, in any case and with spaces around them', () => {
    expect(composerCommand('/compact')).toBe('compact')
    expect(composerCommand('  /CONTEXT  ')).toBe('context')
  })

  it('leaves anything else to the model', () => {
    expect(composerCommand('/compact keep the order ids')).toBeNull()
    expect(composerCommand('/clear')).toBeNull()
    expect(composerCommand('compact')).toBeNull()
    expect(composerCommand('what does /context mean?')).toBeNull()
  })
})
