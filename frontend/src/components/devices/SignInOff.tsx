import { Link } from 'react-router'
import type { SignInUnavailable } from '@/api/devices'

/**
 * What the device pages say when device sign-in is off, not ready, or Trading
 * from devices is turned off, each with the way to the admin page that turns
 * it on. The settings live there (Admin, Device sign-in), never in .env.
 */

/** Where an admin turns device sign-in and Trading from devices on. */
export const DEVICE_SIGN_IN_ADMIN = '/admin/device-sign-in'

function AdminLink() {
  return (
    <Link to={DEVICE_SIGN_IN_ADMIN} className="font-medium underline">
      Admin → Device sign-in
    </Link>
  )
}

export function SignInUnavailableText({ reason }: { reason: SignInUnavailable }) {
  if (reason === 'turned_off') {
    return (
      <>
        Device sign-in is turned off on this server. An admin can turn it on in <AdminLink />.
      </>
    )
  }
  if (reason === 'server_not_ready') {
    return (
      <>
        Device sign-in is not ready on this server. <AdminLink /> says why.
      </>
    )
  }
  return <>Device sign-in is not available on this server.</>
}

export function TradingOffText() {
  return (
    <>
      Trading from devices is turned off on this server. Devices can read market data and your
      account, but cannot place orders. An admin can allow it in <AdminLink />.
    </>
  )
}
