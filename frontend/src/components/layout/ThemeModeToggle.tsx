import { Moon, Sparkles, Sun, Waves } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { themeModeToggleLabel, useThemeStore } from '@/stores/themeStore'

interface ThemeModeToggleProps {
  disabled?: boolean
  className?: string
  iconClassName?: string
}

/**
 * Cycles live UI theme mode: Light -> Dark -> Obsidian Green -> Midnight Blue -> Light.
 */
export function ThemeModeToggle({
  disabled = false,
  className = 'h-8 w-8',
  iconClassName = 'h-4 w-4',
}: ThemeModeToggleProps) {
  const { mode, toggleMode } = useThemeStore()
  const label = themeModeToggleLabel(mode)

  return (
    <Button
      variant="ghost"
      size="icon"
      className={className}
      onClick={toggleMode}
      disabled={disabled}
      title={label}
      aria-label={label}
    >
      {mode === 'light' ? (
        <Sun className={iconClassName} />
      ) : mode === 'dark' ? (
        <Moon className={iconClassName} />
      ) : mode === 'emerald' ? (
        <Sparkles className={cn(iconClassName, 'text-emerald-400')} />
      ) : (
        <Waves className={cn(iconClassName, 'text-sky-400')} />
      )}
    </Button>
  )
}
