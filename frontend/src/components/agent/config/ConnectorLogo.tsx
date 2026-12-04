import { useState } from 'react'
import { connectorLogoPath, type McpConnector } from '@/api/agentMcp'

export const CONNECTOR_LOGO_PX = 24

/**
 * The one image a connector surface may show: a reviewed vendor module's own
 * logo, served by OpenAlgo's logo route. Builtin and custom connectors never
 * get one, whatever the listing says.
 */
export function ConnectorLogo({
  connector,
}: {
  connector: Pick<McpConnector, 'source' | 'has_logo' | 'module_slug' | 'title'>
}) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null)
  const src =
    connector.source === 'module' && connector.has_logo
      ? connectorLogoPath(connector.module_slug)
      : null
  if (!src || src === failedSrc) return null
  return (
    <img
      src={src}
      alt={connector.title}
      width={CONNECTOR_LOGO_PX}
      height={CONNECTOR_LOGO_PX}
      className="h-6 w-6 shrink-0 rounded-sm object-contain"
      loading="lazy"
      decoding="async"
      draggable={false}
      referrerPolicy="no-referrer"
      onError={() => setFailedSrc(src)}
    />
  )
}
