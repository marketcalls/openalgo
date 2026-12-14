import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ProviderIcon } from './providerIcon'

function tile(provider: string, className?: string): HTMLElement {
  const { container } = render(<ProviderIcon provider={provider} className={className} />)
  return container.firstElementChild as HTMLElement
}

describe('ProviderIcon', () => {
  it.each([
    ['openai', 'O'],
    ['anthropic', 'A'],
    ['together_ai', 'T'],
    ['  XAI ', 'X'],
    ['_vllm', 'V'],
    ['', '?'],
    ['--', '?'],
  ])('shows the first letter of %j as %s', (provider, letter) => {
    expect(tile(provider).textContent).toBe(letter)
  })

  it('draws every provider on the same neutral theme colours, with no brand colour', () => {
    const providers = ['openai', 'anthropic', 'xai', 'gemini', 'nvidia', 'some_new_provider']
    const tiles = providers.map((provider) => tile(provider))

    for (const element of tiles) {
      expect(element.getAttribute('style')).toBeNull()
      expect(element.className).toContain('bg-muted')
      expect(element.className).toContain('text-muted-foreground')
      expect(element.className).not.toMatch(/#[0-9a-f]{3,8}|bg-\[/i)
    }
    expect(new Set(tiles.map((element) => element.className)).size).toBe(1)
  })

  it('is decorative beside the provider name', () => {
    const element = tile('openai')
    expect(element).toHaveAttribute('aria-hidden', 'true')
    expect(element).toHaveAttribute('data-provider', 'openai')
  })

  it('takes the caller sizing', () => {
    expect(tile('openai', 'size-6').className).toContain('size-6')
  })
})
