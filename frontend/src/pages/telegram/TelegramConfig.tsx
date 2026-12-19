import {
  ArrowLeft,
  BookOpen,
  CircleCheck,
  ExternalLink,
  Eye,
  EyeOff,
  Info,
  Save,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { webClient } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import { Switch } from '@/components/ui/switch'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

/** A hairline that turns dashed in Analyzer. */
const RULE = '[--tw-border-style:var(--rule-style)]'

/**
 * The page reaches the frame's edges so its panels tile on hairlines (decision 9): the
 * margins undo the frame's padding, and the height keeps the column rule running to the
 * status strip.
 */
const PAGE =
  '-mx-3 -mt-3 flex min-h-[calc(100%+0.75rem)] flex-col md:-mb-3 md:min-h-[calc(100%+1.5rem)] xl:-m-4 xl:min-h-[calc(100%+2rem)]'

/** A panel title with its one-line note beside it, or under it on a phone. */
const PANEL_HEADER = 'flex flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2'
const PANEL_NOTE = 'md:text-xs md:leading-4'

/** A command or value set in running text. */
const CODE = 'rounded-sm bg-raised px-1 py-0.5 font-mono text-xs text-foreground'

interface TelegramConfig {
  has_token: boolean
  bot_username: string | null
  broadcast_enabled: boolean
  rate_limit_per_minute: number
  is_active: boolean
}

export default function TelegramConfig() {
  const [config, setConfig] = useState<TelegramConfig | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isSaving, setIsSaving] = useState(false)

  // Form state
  const [token, setToken] = useState('')
  const [showToken, setShowToken] = useState(false)
  const [broadcastEnabled, setBroadcastEnabled] = useState(true)
  const [rateLimit, setRateLimit] = useState(10)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch on mount; fetchConfig should not re-run on every render
  useEffect(() => {
    fetchConfig()
  }, [])

  const fetchConfig = async () => {
    try {
      const response = await webClient.get<{ status: string; data: TelegramConfig }>(
        '/telegram/api/config'
      )
      const configData = response.data.data
      setConfig(configData)
      setBroadcastEnabled(configData.broadcast_enabled)
      setRateLimit(configData.rate_limit_per_minute)
    } catch (_error) {
      showToast.error('Failed to load configuration', 'telegram')
    } finally {
      setIsLoading(false)
    }
  }

  const handleSave = async () => {
    setIsSaving(true)
    try {
      const updateData: {
        token?: string
        broadcast_enabled: boolean
        rate_limit_per_minute: number
      } = {
        broadcast_enabled: broadcastEnabled,
        rate_limit_per_minute: rateLimit,
      }

      if (token) {
        updateData.token = token
      }

      const response = await webClient.post<{ status: string; message: string }>(
        '/telegram/config',
        updateData
      )

      if (response.data.status === 'success') {
        showToast.success('Configuration saved successfully', 'telegram')
        setToken('') // Clear token field after saving
        fetchConfig() // Refresh config
      } else {
        showToast.error(response.data.message || 'Failed to save configuration', 'telegram')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to save configuration', 'telegram')
    } finally {
      setIsSaving(false)
    }
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16 text-text-2">
        <Spinner size={20} />
      </div>
    )
  }

  return (
    <div className={PAGE}>
      {/* Header */}
      <div
        className={cn(
          'flex min-h-14 items-center gap-2 border-b border-line bg-surface p-3 xl:px-4',
          RULE
        )}
      >
        <Link
          to="/telegram"
          className="-ml-1 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-text-2 hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:size-11"
        >
          <ArrowLeft className="size-4" />
        </Link>
        <h1 className="sr-only">Bot Configuration</h1>
        <p className="text-sm leading-5 text-text-2">Configure your Telegram bot settings</p>
      </div>

      <div className="grid lg:grid-cols-2">
        {/* Bot Token */}
        <Card className={cn('border-0 border-b lg:border-r', RULE)}>
          <CardHeader className={PANEL_HEADER}>
            <CardTitle>Bot Token</CardTitle>
            <CardDescription className={PANEL_NOTE}>
              Your Telegram Bot API token from @BotFather
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {config?.has_token && (
              <div className="flex items-center gap-2 rounded-md border border-profit/40 bg-profit-soft p-3">
                <CircleCheck className="size-4 shrink-0 text-profit" />
                <span className="text-sm leading-5 text-foreground">Token is configured</span>
              </div>
            )}

            <div className="space-y-2">
              <Label>{config?.has_token ? 'Update Token (optional)' : 'Bot Token'}</Label>
              <div className="relative">
                <Input
                  type={showToken ? 'text' : 'password'}
                  placeholder={
                    config?.has_token ? 'Enter new token to update' : 'Enter your bot token'
                  }
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  className="h-9 pr-10 max-md:h-11 max-md:pr-12"
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-lg"
                  className="absolute top-0 right-0 max-md:size-11"
                  onClick={() => setShowToken(!showToken)}
                  aria-label={showToken ? 'Hide bot token' : 'Show bot token'}
                >
                  {showToken ? <EyeOff /> : <Eye />}
                </Button>
              </div>
              <p className="text-xs leading-4 text-text-2">
                Get your token from @BotFather on Telegram
              </p>
            </div>
          </CardContent>
        </Card>

        {/* Settings */}
        <Card className={cn('border-0 border-b', RULE)}>
          <CardHeader className={PANEL_HEADER}>
            <CardTitle>Settings</CardTitle>
            <CardDescription className={PANEL_NOTE}>
              Configure bot behavior and limits
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-6">
            {/* Broadcast Toggle */}
            <div className="flex items-center justify-between gap-4">
              <div>
                <Label>Broadcast Messages</Label>
                <p className="text-sm leading-5 text-text-2">
                  Allow sending broadcast messages to all users
                </p>
              </div>
              <Switch
                // The track is 28 by 16; a phone gets a 44 target around it.
                className="relative max-md:after:absolute max-md:after:-inset-x-2 max-md:after:-inset-y-3.5"
                checked={broadcastEnabled}
                onCheckedChange={setBroadcastEnabled}
              />
            </div>

            {/* Rate Limit */}
            <div className="space-y-2">
              <Label>Rate Limit (messages per minute)</Label>
              <Input
                type="number"
                value={rateLimit}
                onChange={(e) => setRateLimit(parseInt(e.target.value, 10) || 10)}
                min={1}
                max={60}
                className="h-9 w-30 text-right font-mono max-md:h-11"
              />
              <p className="text-xs leading-4 text-text-2">
                Maximum messages per minute per user (1-60)
              </p>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Save Button and Documentation */}
      <div
        className={cn(
          'flex flex-col items-stretch justify-between gap-2 border-b border-line p-3 sm:flex-row sm:items-center xl:px-4',
          RULE
        )}
      >
        <Button variant="secondary" className="max-md:h-11" asChild>
          <a
            href="https://docs.openalgo.in/trading-platform/telegram"
            target="_blank"
            rel="noopener noreferrer"
          >
            <BookOpen />
            View Documentation
            <ExternalLink className="text-text-3" />
          </a>
        </Button>
        <Button className="max-md:h-11" onClick={handleSave} disabled={isSaving}>
          <Save />
          {isSaving ? 'Saving...' : 'Save Configuration'}
        </Button>
      </div>

      <div className="grid flex-1 content-start lg:grid-cols-[2fr_3fr] lg:content-stretch">
        <SetupGuide />
        <BotCommands />
      </div>
    </div>
  )
}

/** The steps to a working bot, beside the commands it answers. */
function SetupGuide() {
  return (
    <Card className={cn('border-0 border-b lg:border-r lg:border-b-0', RULE)}>
      <CardHeader>
        <CardTitle>Quick Setup Guide</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex items-start gap-2 rounded-md border border-info/40 bg-info/16 p-3">
          <Info className="mt-0.5 size-4 shrink-0 text-info" />
          <p className="text-sm leading-5 text-foreground">
            <span className="font-semibold">Need detailed instructions?</span> Visit our complete{' '}
            <a
              href="https://docs.openalgo.in/trading-platform/telegram"
              target="_blank"
              rel="noopener noreferrer"
              className="font-semibold underline decoration-current/45 underline-offset-4 hover:decoration-current"
            >
              Telegram Bot Setup Guide
            </a>{' '}
            for step-by-step instructions with screenshots.
          </p>
        </div>

        <div>
          <h4 className="mb-2 text-sm leading-5 font-semibold text-foreground">Quick Steps:</h4>
          <ol className="list-decimal space-y-1.5 pl-6 text-sm leading-6 text-text-2 marker:font-mono marker:text-xs marker:text-text-3">
            <li>
              Get a bot token from <strong className="text-foreground">@BotFather</strong> on
              Telegram
            </li>
            <li>Paste the token above and click "Save Configuration"</li>
            <li>Start the bot from the dashboard</li>
            <li>
              Open your bot in Telegram and send <code className={CODE}>/start</code>
            </li>
            <li>
              Link your account: <code className={CODE}>/link YOUR_API_KEY YOUR_HOST_URL</code>
            </li>
          </ol>
        </div>
      </CardContent>
    </Card>
  )
}

/** The commands users can send to the bot. */
function BotCommands() {
  return (
    <Card className="min-w-0 border-0">
      <CardHeader className={PANEL_HEADER}>
        <CardTitle>Bot Commands Available</CardTitle>
        <CardDescription className={PANEL_NOTE}>
          Commands users can send to your bot
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="rounded-md bg-raised p-4 font-mono text-xs leading-5 text-foreground xl:columns-2 xl:gap-8 [&>div]:mb-4 [&>div]:break-inside-avoid [&>div:last-child]:mb-0">
          <div>
            <p className="text-text-3"># Account Management</p>
            <p>/start - Initialize bot</p>
            <p>/link &lt;api_key&gt; &lt;host_url&gt; - Link account</p>
            <p>/unlink - Unlink account</p>
            <p>/status - Check connection</p>
          </div>

          <div>
            <p className="text-text-3"># Trading Information</p>
            <p>/menu - Interactive menu</p>
            <p>/orderbook - View orders</p>
            <p>/tradebook - View trades</p>
            <p>/positions - Open positions</p>
            <p>/holdings - View holdings</p>
            <p>/funds - Account funds</p>
            <p>/pnl - P&L summary</p>
          </div>

          <div>
            <p className="text-text-3"># Market Data</p>
            <p>/quote RELIANCE - Get NSE quote</p>
            <p>/quote NIFTY NSE_INDEX - Index quote</p>
          </div>

          <div>
            <p className="text-text-3"># Charts (default: 5m intraday)</p>
            <p>/chart RELIANCE - 5min chart</p>
            <p>/chart RELIANCE NSE daily - Daily chart</p>
            <p>/chart RELIANCE NSE intraday 15m 10 - Custom</p>
            <p>/chart RELIANCE NSE both - Both charts</p>
          </div>

          <div>
            <p>/help - Show all commands</p>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
