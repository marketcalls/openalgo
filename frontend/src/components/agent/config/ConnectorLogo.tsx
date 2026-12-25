import { type ReactNode, useState } from 'react'
import { connectorIconPath, connectorLogoPath, type McpConnector } from '@/api/agentMcp'
import { cn } from '@/lib/utils'

export const CONNECTOR_LOGO_PX = 24

type LogoSource = Pick<McpConnector, 'source' | 'has_logo' | 'module_slug' | 'title' | 'key'> & {
  server_info?: McpConnector['server_info']
}

function logoSrc(connector: LogoSource): string | null {
  if (connector.source === 'module' && connector.has_logo)
    return connectorLogoPath(connector.module_slug)
  if (connector.source === 'custom' && connector.server_info?.has_icon)
    return connectorIconPath(connector.key)
  return null
}

/**
 * The one image a connector surface may show, always from OpenAlgo's own
 * routes: a reviewed vendor module's logo, or the icon a custom server sent,
 * which OpenAlgo checked and serves sandboxed. Builtin connectors never get
 * one, whatever the listing says.
 */
export function ConnectorLogo({
  connector,
  size = 'sm',
  fallback = null,
}: {
  connector: LogoSource
  size?: 'sm' | 'lg'
  /** Shown when the connector has no logo, or its logo did not load. */
  fallback?: ReactNode
}) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null)
  const src = logoSrc(connector)
  if (!src || src === failedSrc) return fallback
  return (
    <img
      src={src}
      alt={connector.title}
      width={CONNECTOR_LOGO_PX}
      height={CONNECTOR_LOGO_PX}
      className={cn('shrink-0 rounded-sm object-contain', size === 'lg' ? 'h-10 w-10' : 'h-6 w-6')}
      loading="lazy"
      decoding="async"
      draggable={false}
      referrerPolicy="no-referrer"
      onError={() => setFailedSrc(src)}
    />
  )
}
