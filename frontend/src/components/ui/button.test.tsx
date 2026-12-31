import { axe, toHaveNoViolations } from 'jest-axe'
import { describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent } from '@/test/test-utils'
import { Button } from './button'

expect.extend(toHaveNoViolations)

describe('Button', () => {
  it('renders with default props', () => {
    render(<Button>Click me</Button>)

    const button = screen.getByRole('button', { name: /click me/i })
    expect(button).toBeInTheDocument()
  })

  it('handles click events', async () => {
    const handleClick = vi.fn()
    const user = userEvent.setup()

    render(<Button onClick={handleClick}>Click me</Button>)

    const button = screen.getByRole('button', { name: /click me/i })
    await user.click(button)

    expect(handleClick).toHaveBeenCalledTimes(1)
  })

  describe('variants', () => {
    it('renders default variant', () => {
      render(<Button variant="default">Default</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-variant', 'default')
    })

    it('renders destructive variant', () => {
      render(<Button variant="destructive">Delete</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-variant', 'destructive')
    })

    it('renders outline variant', () => {
      render(<Button variant="outline">Outline</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-variant', 'outline')
    })

    it('renders secondary variant', () => {
      render(<Button variant="secondary">Secondary</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-variant', 'secondary')
    })

    it('renders ghost variant', () => {
      render(<Button variant="ghost">Ghost</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-variant', 'ghost')
    })

    it('renders link variant', () => {
      render(<Button variant="link">Link</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-variant', 'link')
    })
  })

  describe('sizes', () => {
    it('renders default size', () => {
      render(<Button size="default">Default</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-size', 'default')
    })

    it('renders small size', () => {
      render(<Button size="sm">Small</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-size', 'sm')
    })

    it('renders large size', () => {
      render(<Button size="lg">Large</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-size', 'lg')
    })

    it('renders icon size', () => {
      render(<Button size="icon">Icon</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-size', 'icon')
    })
  })

  describe('variant looks', () => {
    it('renders the added variants with their names', () => {
      render(
        <>
          <Button variant="danger-outline">Logout</Button>
          <Button variant="buy">Buy</Button>
          <Button variant="sell">Sell</Button>
        </>
      )

      expect(screen.getByRole('button', { name: 'Logout' })).toHaveAttribute(
        'data-variant',
        'danger-outline'
      )
      expect(screen.getByRole('button', { name: 'Buy' })).toHaveAttribute('data-variant', 'buy')
      expect(screen.getByRole('button', { name: 'Sell' })).toHaveAttribute('data-variant', 'sell')
    })

    it('fills the primary action with ink, never the accent', () => {
      render(<Button>Save</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveClass('bg-ink', 'text-on-ink')
      expect(button).not.toHaveClass('bg-brand')
    })

    it('fills destructive with loss and on-fill text', () => {
      render(<Button variant="destructive">Delete</Button>)

      expect(screen.getByRole('button')).toHaveClass('bg-loss', 'text-on-fill')
    })

    it('outlines danger-outline in loss on a transparent ground', () => {
      render(<Button variant="danger-outline">Logout</Button>)

      expect(screen.getByRole('button')).toHaveClass('border-loss', 'text-loss', 'bg-transparent')
    })

    it('colours buy and sell as sides, never as profit or loss', () => {
      render(
        <>
          <Button variant="buy">Buy</Button>
          <Button variant="sell">Sell</Button>
        </>
      )

      const buy = screen.getByRole('button', { name: 'Buy' })
      const sell = screen.getByRole('button', { name: 'Sell' })
      expect(buy).toHaveClass('bg-buy', 'text-on-fill')
      expect(sell).toHaveClass('bg-sell', 'text-on-fill')
      expect(buy).not.toHaveClass('bg-profit')
      expect(sell).not.toHaveClass('bg-loss')
    })

    it('draws outline with the edge colour and secondary with a line on raised', () => {
      render(
        <>
          <Button variant="outline">Cancel</Button>
          <Button variant="secondary">Refresh</Button>
        </>
      )

      expect(screen.getByRole('button', { name: 'Cancel' })).toHaveClass('border-edge')
      expect(screen.getByRole('button', { name: 'Refresh' })).toHaveClass(
        'bg-raised',
        'border-line'
      )
    })

    it('keeps ghost quiet at rest', () => {
      render(<Button variant="ghost">Close</Button>)

      expect(screen.getByRole('button')).toHaveClass('bg-transparent', 'text-text-2')
    })

    it('keeps only focus padding on a link, whatever its size', () => {
      render(
        <Button variant="link" size="lg">
          Docs
        </Button>
      )

      const button = screen.getByRole('button')
      expect(button).toHaveClass('px-1')
      expect(button).not.toHaveClass('px-[15px]')
    })

    it('shows the focus ring as a 2px accent outline with a 2px offset', () => {
      render(<Button>Focus me</Button>)

      expect(screen.getByRole('button')).toHaveClass(
        'focus-visible:outline-2',
        'focus-visible:outline-offset-2',
        'focus-visible:outline-ring'
      )
    })

    it('fades a disabled button to half opacity', () => {
      render(<Button disabled>Disabled</Button>)

      expect(screen.getByRole('button')).toHaveClass('disabled:opacity-50')
    })
  })

  describe('size scale', () => {
    it.each([
      ['xs', 'h-6', 'text-xs'],
      ['sm', 'h-7', 'text-xs'],
      ['default', 'h-8', 'text-sm'],
      ['lg', 'h-9', 'text-sm'],
      ['touch', 'h-11', 'text-sm'],
    ] as const)('draws %s at %s with %s labels', (size, height, text) => {
      render(<Button size={size}>Label</Button>)

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('data-size', size)
      expect(button).toHaveClass(height, text)
    })

    it('rounds 24px buttons to 4 and the rest to 6', () => {
      render(
        <>
          <Button size="xs">Small</Button>
          <Button size="sm">Medium</Button>
        </>
      )

      expect(screen.getByRole('button', { name: 'Small' })).toHaveClass('rounded-sm')
      expect(screen.getByRole('button', { name: 'Small' })).not.toHaveClass('rounded-md')
      expect(screen.getByRole('button', { name: 'Medium' })).toHaveClass('rounded-md')
    })

    it.each([
      ['icon-xs', 'size-6'],
      ['icon-sm', 'size-7'],
      ['icon', 'size-8'],
      ['icon-lg', 'size-9'],
      ['icon-touch', 'size-11'],
    ] as const)('draws %s as a %s square', (size, square) => {
      render(
        <Button size={size} aria-label="Refresh">
          R
        </Button>
      )

      const button = screen.getByRole('button', { name: 'Refresh' })
      expect(button).toHaveAttribute('data-size', size)
      expect(button).toHaveClass(square)
    })

    it('lets a caller class win over the size', () => {
      render(
        <Button size="sm" className="h-12">
          Tall
        </Button>
      )

      const button = screen.getByRole('button')
      expect(button).toHaveClass('h-12')
      expect(button).not.toHaveClass('h-7')
    })
  })

  describe('disabled state', () => {
    it('renders disabled button', () => {
      render(<Button disabled>Disabled</Button>)

      const button = screen.getByRole('button')
      expect(button).toBeDisabled()
    })

    it('does not call onClick when disabled', async () => {
      const handleClick = vi.fn()
      const user = userEvent.setup()

      render(
        <Button disabled onClick={handleClick}>
          Disabled
        </Button>
      )

      const button = screen.getByRole('button')
      await user.click(button)

      expect(handleClick).not.toHaveBeenCalled()
    })
  })

  describe('asChild', () => {
    it('renders as child element when asChild is true', () => {
      render(
        <Button asChild>
          <a href="/test">Link Button</a>
        </Button>
      )

      const link = screen.getByRole('link', { name: /link button/i })
      expect(link).toBeInTheDocument()
      expect(link).toHaveAttribute('href', '/test')
    })
  })

  describe('accessibility', () => {
    it('has no accessibility violations with default props', async () => {
      const { container } = render(<Button>Click me</Button>)

      const results = await axe(container)
      expect(results).toHaveNoViolations()
    })

    it('has no accessibility violations when disabled', async () => {
      const { container } = render(<Button disabled>Disabled</Button>)

      const results = await axe(container)
      expect(results).toHaveNoViolations()
    })

    it('has no accessibility violations with icon-only button when aria-label is provided', async () => {
      const { container } = render(
        <Button size="icon" aria-label="Close dialog">
          X
        </Button>
      )

      const results = await axe(container)
      expect(results).toHaveNoViolations()
    })

    it('has no accessibility violations in the added variants and sizes', async () => {
      const { container } = render(
        <>
          <Button variant="danger-outline" size="xs">
            Logout
          </Button>
          <Button variant="buy" size="touch">
            Buy
          </Button>
          <Button variant="sell">Sell</Button>
          <Button variant="ghost" size="icon-touch" aria-label="Search">
            S
          </Button>
        </>
      )

      const results = await axe(container)
      expect(results).toHaveNoViolations()
    })

    it('is focusable', () => {
      render(<Button>Focus me</Button>)

      const button = screen.getByRole('button')
      button.focus()

      expect(document.activeElement).toBe(button)
    })

    it('supports aria attributes', () => {
      render(
        <Button aria-expanded="true" aria-haspopup="menu">
          Menu
        </Button>
      )

      const button = screen.getByRole('button')
      expect(button).toHaveAttribute('aria-expanded', 'true')
      expect(button).toHaveAttribute('aria-haspopup', 'menu')
    })
  })
})
