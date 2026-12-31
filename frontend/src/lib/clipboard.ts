/**
 * Put text on the clipboard, and say whether it landed.
 *
 * `navigator.clipboard` exists only in a secure context, so on a self-hosted
 * install reached over plain http on a LAN address it is undefined, and a
 * permissions policy can reject it even on https. The hidden textarea and
 * `execCommand('copy')` path is the one most installs take.
 */
export async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Fall through to the textarea path.
    }
  }
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  try {
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    document.body.removeChild(area)
  }
}
