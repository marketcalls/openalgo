// components/flow/EditorAccount.tsx
// The account end of the Flow editor's band: broker, mode plate, the Live and
// Analyze switch, light or dark, and the profile menu. Presentational only:
// the editor owns every handler and passes it in unchanged.

import { BarChart3, BookOpen, LogOut, Moon, Sun, Zap } from 'lucide-react'
import type { ComponentType } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'
import { RULE } from './EditorFrame'

// Tablet hit areas reach 36 (decision 15); the 1280 band keeps the drawn 28.
const TABLET_HIT = 'md:max-xl:size-9'

// The app header's mode plate: Live is a solid ink plate, and the .analyzer class redraws it as a
// dashed accent outline, so the colours follow the look and never the mode read for the words.
const MODE_PLATE =
  'inline-flex shrink-0 items-center rounded-sm border border-ink bg-ink font-mono text-xs leading-4 font-medium tracking-[0.06em] whitespace-nowrap text-on-ink uppercase [.analyzer_&]:border-dashed [.analyzer_&]:border-brand [.analyzer_&]:bg-brand-soft [.analyzer_&]:text-brand'

interface ProfileMenuItem {
  href: string
  label: string
  icon: ComponentType<{ className?: string }>
}

interface EditorAccountProps {
  broker?: string | null
  username?: string | null
  appMode: 'live' | 'analyzer'
  mode: 'light' | 'dark'
  isTogglingMode: boolean
  onModeToggle: () => void
  onThemeToggle: () => void
  profileMenuItems: ProfileMenuItem[]
  onNavigate: (href: string) => void
  onLogout: () => void
  /** Where the cluster shows: the editor renders one per band layout, so each sits in reading order. */
  className?: string
}

export function EditorAccount({
  broker,
  username,
  appMode,
  mode,
  isTogglingMode,
  onModeToggle,
  onThemeToggle,
  profileMenuItems,
  onNavigate,
  onLogout,
  className,
}: EditorAccountProps) {
  return (
    <div className={cn('flex shrink-0 items-center gap-1', className)}>
      <span
        aria-hidden="true"
        className={cn('border-line mr-1 hidden h-5 border-l xl:block', RULE)}
      />
      {broker && (
        <Badge variant="outline" className="hidden font-mono lg:flex">
          {broker}
        </Badge>
      )}

      {/* Mode Badge */}
      <span className={cn(MODE_PLATE, 'h-5 px-1.5')}>
        {/* The app's toolbar plate: the long words only from 1800, where the band has room. */}
        <span className="hidden min-[1800px]:inline">
          {appMode === 'live' ? 'Live Mode' : 'Analyze Mode'}
        </span>
        <span className="min-[1800px]:hidden">{appMode === 'live' ? 'Live' : 'Analyze'}</span>
      </span>

      {/* Mode Toggle */}
      <Button
        variant="ghost"
        size="icon-sm"
        className={TABLET_HIT}
        onClick={onModeToggle}
        disabled={isTogglingMode}
        title={`Switch to ${appMode === 'live' ? 'Analyze' : 'Live'} mode`}
        aria-label={`Switch to ${appMode === 'live' ? 'Analyze' : 'Live'} mode`}
      >
        {isTogglingMode ? (
          <div className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent" />
        ) : appMode === 'live' ? (
          <Zap />
        ) : (
          <BarChart3 />
        )}
      </Button>

      {/* Theme Toggle */}
      <Button
        variant="ghost"
        size="icon-sm"
        className={TABLET_HIT}
        onClick={onThemeToggle}
        disabled={appMode !== 'live'}
        title={mode === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
        aria-label={mode === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
      >
        {mode === 'light' ? <Sun /> : <Moon />}
      </Button>

      {/* Profile Dropdown */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon-sm"
            className={cn(
              'group ml-0.5 rounded-full hover:bg-transparent active:bg-transparent data-[state=open]:bg-transparent',
              TABLET_HIT
            )}
            aria-label="Open profile menu"
          >
            <span className="bg-ink text-on-ink outline-brand group-hover:bg-ink/88 flex size-7 items-center justify-center rounded-full text-xs leading-4 font-semibold uppercase outline-offset-2 group-data-[state=open]:outline-2">
              {username?.[0]?.toUpperCase() || 'O'}
            </span>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56">
          {profileMenuItems.map((item) => (
            <DropdownMenuItem
              key={item.href}
              onSelect={() => onNavigate(item.href)}
              className="cursor-pointer"
            >
              <item.icon className="size-4" />
              {item.label}
            </DropdownMenuItem>
          ))}
          <DropdownMenuItem asChild>
            <a
              href="https://docs.openalgo.in"
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-2"
            >
              <BookOpen className="size-4" />
              Docs
            </a>
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onClick={onLogout}>
            <LogOut className="size-4" />
            Logout
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}
