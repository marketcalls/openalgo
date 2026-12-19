import { useEffect, useState } from 'react'
import { readJsonReply } from '@/lib/jsonReply'

interface AppInfoReply {
  status?: string
  version?: string
}

/**
 * The platform version from GET /auth/app-info, asked once when the caller
 * mounts. The route needs no sign-in, so the public pages' footer and the
 * signed-in pages' status strip read the same reply. Empty until the reply
 * arrives, and it stays empty when the request fails or carries no version:
 * the version is a label, and its absence blocks nothing.
 */
export function useAppVersion(): string {
  const [version, setVersion] = useState('')

  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no reply can race another, and a reply after unmount only sets state React ignores
  useEffect(() => {
    const fetchVersion = async () => {
      try {
        const response = await fetch('/auth/app-info')
        const data = await readJsonReply<AppInfoReply>(response)
        if (data.status === 'success') {
          setVersion(data.version ?? '')
        }
      } catch (_error) {}
    }

    fetchVersion()
  }, [])

  return version
}
