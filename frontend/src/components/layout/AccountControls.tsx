import { BarChart3, LogOut, Moon, Sun, Zap } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { authApi } from '@/api/auth'
import { LogoutConfirmDialog } from '@/components/auth/LogoutConfirmDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { isOffsite, type NavItem } from '@/config/navigation'
import { useAccountMenu } from '@/hooks/useAccountMenu'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

/**
 * The Live and Analyze switch with its toasts, and the light and dark toggle.
 * The header and the phone menu both run this one copy, so switching mode
 * means the same thing wherever the trader does it.
 */
function useModeControls() {
  const { mode, appMode, toggleMode, toggleAppMode, isTogglingMode } = useThemeStore()

  const handleModeToggle = async () => {
    const result = await toggleAppMode()
    if (result.success) {
      const newMode = useThemeStore.getState().appMode
      showToast.success(`Switched to ${newMode === 'live' ? 'Live' : 'Analyze'} mode`)

      // Show warning toast when enabling analyzer mode (like old UI)
      if (newMode === 'analyzer') {
        setTimeout(() => {
          showToast.warning('Analyzer (Sandbox) mode is for testing purposes only', undefined, {
            duration: 10000,
          })
        }, 2000)
      }
    } else {
      showToast.error(result.message || 'Failed to toggle mode')
    }
  }

  return {
    mode,
    appMode,
    isTogglingMode,
    toggleMode,
    handleModeToggle,
    modeSwitchLabel: `Switch to ${appMode === 'live' ? 'Analyze' : 'Live'} mode`,
    themeToggleLabel: mode === 'light' ? 'Switch to dark mode' : 'Switch to light mode',
  }
}

// Live is a solid ink plate. Analyzer redraws it as a dashed accent outline on
// the soft accent through the .analyzer class, so the plate's colours come from
// the look and never from the mode this component reads for its words. Pages
// that draw their own band import this one class and add only their own size and
// hover, so every plate in the app reads the same.
export const MODE_PLATE =
  'inline-flex shrink-0 items-center rounded-sm border border-ink bg-ink font-mono text-xs leading-4 font-medium tracking-[0.06em] whitespace-nowrap text-on-ink uppercase [.analyzer_&]:border-dashed [.analyzer_&]:border-brand [.analyzer_&]:bg-brand-soft [.analyzer_&]:text-brand'

function ModeGlyph({ toggling, live }: { toggling: boolean; live: boolean }) {
  if (toggling) {
    return (
      <div className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent" />
    )
  }
  return live ? <Zap className="size-4" /> : <BarChart3 className="size-4" />
}

function MenuPage({ item }: { item: NavItem }) {
  const navigate = useNavigate()
  if (item.external) {
    const newTab = isOffsite(item) ? { target: '_blank', rel: 'noopener noreferrer' } : {}
    return (
      <DropdownMenuItem asChild className="cursor-pointer">
        <a href={item.href} {...newTab}>
          <item.icon />
          {item.label}
        </a>
      </DropdownMenuItem>
    )
  }
  return (
    <DropdownMenuItem onSelect={() => navigate(item.href)} className="cursor-pointer">
      <item.icon />
      {item.label}
    </DropdownMenuItem>
  )
}

/**
 * The account end of the app's header: the broker, which mode the platform is
 * in, the switch between Live and Analyze, light or dark, and the profile menu.
 *
 * One component in two places. The app's top bar shows it on every page, and
 * the charting terminal, which gives the whole viewport to the chart and has
 * no app bar, shows it at the end of its toolbar row. Both run the same mode
 * switch, the same warnings and the same logout, so the terminal cannot drift
 * into a second idea of what switching mode means.
 *
 * `variant` changes metrics only. The app bar keeps the breakpoints its fit
 * test holds it to and gives phones 44 targets; below 768 its mode switch and
 * theme toggle move into the phone menu (`AccountModeActions`). The toolbar
 * sizes everything to the terminal's 28px controls and keeps all four at every
 * width.
 *
 * `menu` says what the profile menu holds. `account` is the account's own pages
 * and Logout, where the rail or the phone menu lists every other page. `pages`
 * adds those pages in groups, where nothing else on the screen leads to them.
 */
export function AccountControls({
  variant = 'navbar',
  menu,
}: {
  variant?: 'navbar' | 'toolbar'
  menu: 'account' | 'pages'
}) {
  const navigate = useNavigate()
  const [showLogoutDialog, setShowLogoutDialog] = useState(false)
  const { user, logout } = useAuthStore()
  const {
    mode,
    appMode,
    isTogglingMode,
    toggleMode,
    handleModeToggle,
    modeSwitchLabel,
    themeToggleLabel,
  } = useModeControls()
  const toolbar = variant === 'toolbar'

  const { account, groups } = useAccountMenu()

  const handleLogout = async () => {
    try {
      await authApi.logout()
      logout()
      navigate('/login')
      showToast.success('Logged out successfully')
    } catch {
      logout()
      navigate('/login')
    }
  }

  const switchSize = toolbar ? 'icon-sm' : 'icon'
  // Phones reach these two through the menu sheet, which leaves the bar room
  // for the page title.
  const switchPlace = toolbar ? undefined : 'hidden md:inline-flex'
  const modeLabel = appMode === 'live' ? 'Live' : 'Analyze'

  return (
    <>
      {/* Broker badge: hidden below lg to keep the bar within narrow
          (portrait/small-laptop) widths */}
      {user?.broker && (
        <Badge variant="outline" className="hidden font-mono lg:flex">
          {user.broker}
        </Badge>
      )}

      {/* Mode plate */}
      <span className={cn(MODE_PLATE, toolbar ? 'h-5 px-1.5' : 'h-6 px-2')}>
        {/* The toolbar shares its row with the whole chart toolbar, so the long
            wording waits for a wider screen there than in the navbar. */}
        <span className={toolbar ? 'hidden min-[1800px]:inline' : 'hidden 2xl:inline'}>
          {modeLabel} Mode
        </span>
        <span className={toolbar ? 'min-[1800px]:hidden' : '2xl:hidden'}>{modeLabel}</span>
      </span>

      {/* Mode Toggle */}
      <Button
        variant="ghost"
        size={switchSize}
        className={switchPlace}
        onClick={handleModeToggle}
        disabled={isTogglingMode}
        title={modeSwitchLabel}
        aria-label={modeSwitchLabel}
      >
        <ModeGlyph toggling={isTogglingMode} live={appMode === 'live'} />
      </Button>

      {/* Theme Toggle */}
      <Button
        variant="ghost"
        size={switchSize}
        className={switchPlace}
        onClick={toggleMode}
        disabled={appMode !== 'live'}
        title={themeToggleLabel}
        aria-label={themeToggleLabel}
      >
        {mode === 'light' ? <Sun className="size-4" /> : <Moon className="size-4" />}
      </Button>

      {/* Profile Dropdown */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size={switchSize}
            className={cn(
              'group rounded-full hover:bg-transparent active:bg-transparent data-[state=open]:bg-transparent',
              toolbar ? 'ml-0.5' : 'size-11 md:size-8'
            )}
            aria-label="Open user menu"
          >
            <span className="flex size-7 items-center justify-center rounded-full bg-ink text-xs leading-4 font-semibold text-on-ink uppercase outline-brand outline-offset-2 group-hover:bg-ink/88 group-data-[state=open]:outline-2">
              {user?.username?.[0]?.toUpperCase() || 'O'}
            </span>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className={cn('w-56', menu === 'pages' && 'sm:w-96')}>
          {account.map((item) => (
            <MenuPage key={item.href} item={item} />
          ))}
          {menu === 'pages' && (
            // Two columns, so Logout stays in view on a laptop's window.
            <div className="sm:columns-2 sm:gap-1">
              {groups.map((group) => (
                <DropdownMenuGroup
                  key={group.label}
                  aria-label={group.label}
                  className="break-inside-avoid"
                >
                  <DropdownMenuLabel aria-hidden="true" className="pt-2 pb-1">
                    {group.label}
                  </DropdownMenuLabel>
                  {group.items.map((item) => (
                    <MenuPage key={item.href} item={item} />
                  ))}
                </DropdownMenuGroup>
              ))}
            </div>
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onClick={() => setShowLogoutDialog(true)}>
            <LogOut className="size-4" />
            Logout
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <LogoutConfirmDialog
        open={showLogoutDialog}
        onOpenChange={setShowLogoutDialog}
        onConfirm={handleLogout}
      />
    </>
  )
}

// A 44 row on the phone sheet's surface: hover and press one step up.
const SHEET_ROW =
  'flex h-11 min-w-0 flex-1 items-center gap-3 rounded-md px-3 text-left text-sm text-foreground transition-colors duration-120 ease-out outline-ring hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 active:bg-pressed disabled:pointer-events-none disabled:opacity-50 motion-reduce:transition-none touch-manipulation'

/**
 * The mode switch and theme toggle as rows of the phone menu, where the app
 * bar has no room for them. Same handlers as `AccountControls`; the broker
 * badge rides beside the mode row as the bar shows it beside the plate.
 */
export function AccountModeActions({ className }: { className?: string }) {
  const user = useAuthStore((state) => state.user)
  const {
    mode,
    appMode,
    isTogglingMode,
    toggleMode,
    handleModeToggle,
    modeSwitchLabel,
    themeToggleLabel,
  } = useModeControls()

  return (
    <div className={cn('flex flex-col', className)}>
      <div className="flex items-center gap-2 pr-3">
        <button
          type="button"
          className={SHEET_ROW}
          onClick={handleModeToggle}
          disabled={isTogglingMode}
        >
          <span className="flex size-5 shrink-0 items-center justify-center text-text-2">
            <ModeGlyph toggling={isTogglingMode} live={appMode === 'live'} />
          </span>
          {modeSwitchLabel}
        </button>
        {user?.broker && (
          <Badge variant="outline" className="font-mono">
            {user.broker}
          </Badge>
        )}
      </div>
      <button
        type="button"
        className={SHEET_ROW}
        onClick={toggleMode}
        disabled={appMode !== 'live'}
      >
        <span className="flex size-5 shrink-0 items-center justify-center text-text-2">
          {mode === 'light' ? <Sun className="size-5" /> : <Moon className="size-5" />}
        </span>
        {themeToggleLabel}
      </button>
    </div>
  )
}
