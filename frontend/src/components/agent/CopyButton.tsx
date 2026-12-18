import { Check, Copy } from 'lucide-react'
import { useCallback, useState } from 'react'
import { Button } from '@/components/ui/button'

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false)

  const copy = useCallback(() => {
    const done = () => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    }
    // `navigator.clipboard` is missing on an insecure origin, which a
    // self-hosted install reached over plain http on a LAN address is.
    if (navigator.clipboard?.writeText) {
      navigator.clipboard
        .writeText(text)
        .then(done)
        .catch(() => undefined)
      return
    }
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    try {
      document.execCommand('copy')
      done()
    } catch {
      // Copying is a convenience. A browser that refuses it is not an error
      // worth interrupting the answer for.
    } finally {
      document.body.removeChild(area)
    }
  }, [text])

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      onClick={copy}
      aria-label={label}
      className="h-6 gap-1.5 px-2 text-[11px] text-muted-foreground hover:text-foreground"
    >
      {copied ? (
        <Check className="h-3 w-3" aria-hidden />
      ) : (
        <Copy className="h-3 w-3" aria-hidden />
      )}
      {copied ? 'Copied' : 'Copy'}
    </Button>
  )
}
