import { Apple, Circle, Download as DownloadIcon, ExternalLink, Monitor } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link } from 'react-router'
import { DraftTape } from '@/components/layout/DraftTape'
import { HairlineGrid } from '@/components/public/HairlineGrid'
import { DISPLAY, RULE, TEXT_LINK, TILE } from '@/components/public/publicStyles'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn } from '@/lib/utils'

// Download keeps a 40 desktop gutter (48 on Home and FAQ), so three companion
// columns keep a readable table.
const INSET = 'px-4 md:px-6 xl:px-10'

type Platform = 'windows' | 'mac' | 'linux'

interface DownloadItem {
  platform: string
  url: string
  label: string
}

interface ExplainerSection {
  title: string
  items: ReactNode[]
}

interface Product {
  id: string
  name: string
  version: string
  license: string
  description: ReactNode
  releaseUrl: string
  checksumsUrl?: string
  /** Installers per operating system, shown as tabs. */
  downloads?: Record<Platform, DownloadItem[]>
  /** A single download that is not tied to one operating system. */
  files?: DownloadItem[]
  sections: ExplainerSection[]
  requirements?: ReactNode[]
  installSteps?: ReactNode[]
  notes?: ReactNode[]
}

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-sm bg-raised px-1 py-px font-mono text-xs text-foreground [overflow-wrap:anywhere]">
      {children}
    </code>
  )
}

function ExternalTextLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={TEXT_LINK}>
      {children}
    </a>
  )
}

// Every way to reach one OpenAlgo. The phone and TV apps sign in to the trader's
// own server with a code approved in Admin, Device sign-in.
const WAYS_TO_USE: { name: string; detail: ReactNode }[] = [
  { name: 'OpenAlgo web', detail: 'On your own server, in any browser. You are using it now.' },
  {
    name: 'OpenAlgo Desktop',
    detail: 'The whole platform on your own computer. Download it below.',
  },
  {
    name: 'Android',
    detail: (
      <>
        Phone app on{' '}
        <ExternalTextLink href="https://play.google.com/store/apps/details?id=in.openalgo.mobile">
          Google Play
        </ExternalTextLink>
        . Signs in to your OpenAlgo with a code.
      </>
    ),
  },
  {
    name: 'Android TV',
    detail: (
      <>
        Charts on your TV, signed in with a code.{' '}
        <ExternalTextLink href="https://docs.openalgo.in/trading-platform/tv-app">
          How to install
        </ExternalTextLink>
        .
      </>
    ),
  },
  { name: 'iOS', detail: 'Coming soon.' },
]

const OPENALGO_DESKTOP_VERSION = '1.0.5'
const openalgoDesktopBase = `https://github.com/marketcalls/openalgo-desktop/releases/download/v${OPENALGO_DESKTOP_VERSION}`
const openalgoDesktopFile = (suffix: string) =>
  `${openalgoDesktopBase}/OpenAlgo.Desktop_${OPENALGO_DESKTOP_VERSION}_${suffix}`

const FASTSCALPER_VERSION = '0.1.0'
const fastscalperBase = `https://github.com/marketcalls/fastscalper-tauri/releases/download/v${FASTSCALPER_VERSION}`

const CHROME_PLUGIN_VERSION = '1.0'
const EXCEL_ADDIN_VERSION = '1.0.7'

const products: Product[] = [
  {
    id: 'openalgo-desktop',
    name: 'OpenAlgo Desktop',
    version: OPENALGO_DESKTOP_VERSION,
    license: 'AGPL-3.0',
    description:
      'OpenAlgo on your own computer. Install, sign in, connect your broker and trade. There is no server to set up, no Python to install and no .env file: every setting and credential is entered inside the app.',
    releaseUrl: `https://github.com/marketcalls/openalgo-desktop/releases/tag/v${OPENALGO_DESKTOP_VERSION}`,
    checksumsUrl: `${openalgoDesktopBase}/SHA256SUMS.txt`,
    downloads: {
      windows: [
        {
          platform: 'Windows 10 / 11 (x64)',
          url: openalgoDesktopFile('x64-setup.exe'),
          label: 'Download EXE',
        },
      ],
      mac: [
        {
          platform: 'macOS Apple Silicon (M1 and later)',
          url: openalgoDesktopFile('aarch64.dmg'),
          label: 'Download DMG',
        },
        {
          platform: 'macOS Intel',
          url: openalgoDesktopFile('x64.dmg'),
          label: 'Download DMG',
        },
      ],
      linux: [
        {
          platform: 'Ubuntu / Debian x64',
          url: openalgoDesktopFile('amd64.deb'),
          label: 'Download DEB',
        },
        {
          platform: 'AppImage x64',
          url: openalgoDesktopFile('amd64.AppImage'),
          label: 'Download AppImage',
        },
        {
          platform: 'Ubuntu / Debian ARM64',
          url: openalgoDesktopFile('arm64.deb'),
          label: 'Download DEB',
        },
        {
          platform: 'AppImage ARM64',
          url: openalgoDesktopFile('aarch64.AppImage'),
          label: 'Download AppImage',
        },
      ],
    },
    sections: [
      {
        title: 'Works like OpenAlgo web',
        items: [
          'The same screens, REST API and market data WebSocket, on the same addresses (127.0.0.1:5000 and 8765).',
          'Connects to all 40 brokers of OpenAlgo web, Indian brokers and crypto exchanges alike.',
          'TradingView, Amibroker, Excel, the Python SDK and MCP clients connect to it unchanged.',
        ],
      },
      {
        title: 'Built in',
        items: [
          'Strategy module with stop, target and trailing stop rules.',
          'Flow, the no-code workflow builder, new in 1.0.5.',
          'Charting terminal and scalping terminal.',
          'Options tools: option chain, Greeks, OI tracker, strategy builder and more.',
          'Sandbox mode (analyzer mode) for trying a strategy without real orders.',
        ],
      },
      {
        title: 'Safety',
        items: [
          'Broker credentials and keys are stored encrypted, with a key locked by your OpenAlgo password.',
          'Updates are signed and checked before they install.',
          'Free and open source.',
        ],
      },
    ],
    notes: [
      'The installers are not code-signed yet, so Windows and macOS show a warning the first time the app is opened.',
      <>
        On an Apple Silicon Mac, if macOS says the app &quot;is damaged and can&apos;t be
        opened&quot;, the file is not damaged: the app is not yet notarized by Apple. Do not move it
        to the Trash. In Terminal, run{' '}
        <Code>xattr -dr com.apple.quarantine &quot;/Applications/OpenAlgo Desktop.app&quot;</Code>{' '}
        and open the app again.{' '}
        <ExternalTextLink href="https://docs.openalgo.in/openalgo-desktop/install-on-macos">
          Step by step guide
        </ExternalTextLink>
        .
      </>,
      'Python Strategies stay on OpenAlgo web.',
      'Already installed? OpenAlgo Desktop offers new versions as an in-app update.',
    ],
  },
  {
    id: 'fastscalper',
    name: 'FastScalper Desktop',
    version: FASTSCALPER_VERSION,
    license: 'MIT',
    description:
      'A lightweight desktop app for quick scalping orders. It sends every order through your OpenAlgo, so it works with whichever broker you are logged in to.',
    releaseUrl: `https://github.com/marketcalls/fastscalper-tauri/releases/tag/v${FASTSCALPER_VERSION}`,
    downloads: {
      windows: [
        {
          platform: 'Windows (MSI)',
          url: `${fastscalperBase}/fastscalper_${FASTSCALPER_VERSION}_x64_en-US.msi`,
          label: 'Download MSI',
        },
        {
          platform: 'Windows (EXE)',
          url: `${fastscalperBase}/fastscalper_${FASTSCALPER_VERSION}_x64-setup.exe`,
          label: 'Download EXE',
        },
      ],
      mac: [
        {
          platform: 'Mac Universal',
          url: `${fastscalperBase}/fastscalper_${FASTSCALPER_VERSION}_universal.dmg`,
          label: 'Download DMG',
        },
        {
          platform: 'Mac Universal (Portable)',
          url: `${fastscalperBase}/fastscalper_${FASTSCALPER_VERSION}_universal_mac.zip`,
          label: 'Download ZIP',
        },
      ],
      linux: [
        {
          platform: 'Ubuntu / Debian',
          url: `${fastscalperBase}/fastscalper_${FASTSCALPER_VERSION}_amd64.deb`,
          label: 'Download DEB',
        },
        {
          platform: 'Fedora / Red Hat',
          url: `${fastscalperBase}/fastscalper-${FASTSCALPER_VERSION}-1.x86_64.rpm`,
          label: 'Download RPM',
        },
        {
          platform: 'AppImage',
          url: `${fastscalperBase}/fastscalper_${FASTSCALPER_VERSION}_amd64.AppImage`,
          label: 'Download AppImage',
        },
      ],
    },
    sections: [
      {
        title: 'Trading',
        items: [
          'One-click Long Entry, Long Exit, Short Entry and Short Exit (LE, LX, SE, SX).',
          'CNC, MIS and NRML products.',
          'Voice alerts confirm each order, and can be turned off.',
        ],
      },
      {
        title: 'Settings',
        items: [
          'API key and host URL of your OpenAlgo.',
          'Exchange and product.',
          'Settings are kept between sessions.',
        ],
      },
      {
        title: 'Platforms',
        items: [
          'Windows.',
          'Intel and Apple Silicon Macs (one universal build).',
          'Ubuntu, Debian and Fedora.',
        ],
      },
    ],
  },
  {
    id: 'chrome-plugin',
    name: 'Chrome Plugin',
    version: CHROME_PLUGIN_VERSION,
    license: 'MIT',
    description:
      'Trade from your browser. The extension adds a small row of LE, LX, SE and SX buttons to any web page you are reading, and sends each order to your OpenAlgo.',
    releaseUrl: `https://github.com/marketcalls/openalgo-chrome/releases/tag/v${CHROME_PLUGIN_VERSION}`,
    files: [
      {
        platform: 'Chrome extension (Windows, macOS, Linux)',
        url: `https://github.com/marketcalls/openalgo-chrome/releases/download/v${CHROME_PLUGIN_VERSION}/openalgo-chrome.zip`,
        label: 'Download ZIP',
      },
    ],
    sections: [
      {
        title: 'What it does',
        items: [
          'Long Entry, Long Exit, Short Entry and Short Exit buttons on any web page.',
          'A compact bar you can drag anywhere on the screen.',
          'A notification after each order, so you see the result at once.',
        ],
      },
      {
        title: 'Settings',
        items: [
          'Host URL and API key of your OpenAlgo.',
          'Symbol, exchange (NSE, BSE, NFO, BFO, MCX, CDS), product (MIS, NRML, CNC) and quantity.',
        ],
      },
    ],
    installSteps: [
      <>
        Download <Code>openalgo-chrome.zip</Code> and unzip it.
      </>,
      <>
        Open <Code>chrome://extensions</Code> in Chrome.
      </>,
      'Turn on Developer mode, at the top right.',
      <>
        Click Load unpacked and select the unzipped <Code>openalgo-chrome</Code> folder.
      </>,
      'Open the extension settings from its menu (the three vertical dots), fill in every field and click Save before placing an order.',
    ],
    notes: [
      'The extension is not on the Chrome Web Store yet, which is why it is loaded with Developer mode.',
    ],
  },
  {
    id: 'excel-addin',
    name: 'Excel Add-in',
    version: EXCEL_ADDIN_VERSION,
    license: 'MIT',
    description:
      'Trade and analyse from Microsoft Excel. 82 worksheet functions cover orders, market data, option chains and Greeks, and stream live prices into cells.',
    releaseUrl: `https://github.com/marketcalls/OpenAlgo-Excel/releases/tag/v${EXCEL_ADDIN_VERSION}`,
    files: [
      {
        platform: 'Windows installer (32-bit and 64-bit Excel)',
        url: `https://github.com/marketcalls/OpenAlgo-Excel/releases/download/v${EXCEL_ADDIN_VERSION}/OpenAlgoSetup.exe`,
        label: 'Download EXE',
      },
    ],
    sections: [
      {
        title: 'Orders',
        items: [
          'Place, modify and cancel orders from a cell.',
          'Smart, basket, split, options and GTT orders, and closing positions.',
        ],
      },
      {
        title: 'Market data and options',
        items: [
          'Quotes, market depth and historical candles.',
          'Live LTP, quote and depth streamed into cells.',
          'Option chain, Greeks and synthetic futures.',
        ],
      },
      {
        title: 'Account',
        items: [
          'Funds, order book, trade book, positions, holdings and margin.',
          'Switch between sandbox mode and live trading.',
          'Telegram and WhatsApp notifications.',
        ],
      },
    ],
    requirements: [
      'Windows with Microsoft Excel (Microsoft 365 recommended).',
      <>
        The{' '}
        <ExternalTextLink href="https://dotnet.microsoft.com/en-us/download/dotnet/8.0">
          .NET 8 Desktop Runtime
        </ExternalTextLink>
        .
      </>,
    ],
    installSteps: [
      'Install the .NET 8 Desktop Runtime, then restart your computer.',
      <>
        Run <Code>OpenAlgoSetup.exe</Code>. It picks the 32-bit or 64-bit add-in to match your
        Excel.
      </>,
      <>
        In any cell, enter <Code>=oa_api(&quot;your_api_key&quot;)</Code> once. If OpenAlgo is not
        at http://127.0.0.1:5000, add the address:{' '}
        <Code>
          =oa_api(&quot;your_api_key&quot;, &quot;v1&quot;, &quot;https://your-host&quot;)
        </Code>
        . The key is saved for later sessions.
      </>,
    ],
    notes: [
      <>
        An order formula sends its order whenever Excel calculates it.{' '}
        <Code>=oa_trading_enabled(FALSE)</Code> stops order functions from sending, for example
        before a full recalculation.
      </>,
      'Upgrading from 1.0.6 or earlier? A few function names changed: the release notes list the old and new names.',
      <>
        Every function is described in the{' '}
        <ExternalTextLink href="https://docs.openalgo.in/trading-platform/excel">
          Excel documentation
        </ExternalTextLink>
        .
      </>,
    ],
  },
]

const platformOrder: Platform[] = ['windows', 'mac', 'linux']

function detectPlatform(): Platform {
  if (typeof navigator === 'undefined') return 'windows'
  const ua = navigator.userAgent.toLowerCase()
  if (ua.includes('mac')) return 'mac'
  if (ua.includes('linux') && !ua.includes('android')) return 'linux'
  return 'windows'
}

function PlatformLabel({ platform }: { platform: Platform }) {
  if (platform === 'mac') {
    return (
      <>
        <Apple aria-hidden="true" />
        macOS
      </>
    )
  }
  if (platform === 'linux') {
    return (
      <>
        <Circle aria-hidden="true" />
        Linux
      </>
    )
  }
  return (
    <>
      <Monitor aria-hidden="true" />
      Windows
    </>
  )
}

function DownloadTable({
  items,
  version,
  primaryFirst = false,
  ruleTop = false,
}: {
  items: DownloadItem[]
  version: string
  /** The first row is the page's one primary: OpenAlgo Desktop for this computer. */
  primaryFirst?: boolean
  /** A table with no tabs above it draws its own top rule. */
  ruleTop?: boolean
}) {
  return (
    <div className={cn('border-b border-line', ruleTop && 'border-t', RULE)}>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Platform</TableHead>
            <TableHead className="hidden sm:table-cell">Version</TableHead>
            <TableHead className="text-right">Download</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((item, index) => (
            <TableRow key={item.url} className="h-14 md:h-11">
              <TableCell className="whitespace-normal font-medium">{item.platform}</TableCell>
              <TableCell className="hidden font-mono text-text-2 sm:table-cell">
                v{version}
              </TableCell>
              <TableCell className="w-px text-right">
                <Button
                  variant={primaryFirst && index === 0 ? 'default' : 'secondary'}
                  asChild
                  className="max-md:h-11"
                >
                  <a href={item.url} target="_blank" rel="noopener noreferrer">
                    <DownloadIcon />
                    {item.label}
                  </a>
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function ListBlock({
  title,
  items,
  ordered,
  className,
}: {
  title: string
  items: ReactNode[]
  ordered?: boolean
  className?: string
}) {
  const ListTag = ordered ? 'ol' : 'ul'
  return (
    <div className={cn('space-y-2', className)}>
      <h3 className="text-sm leading-5 font-semibold text-foreground">{title}</h3>
      <ListTag
        className={cn(
          'space-y-1.5 pl-5 text-sm leading-5 text-text-2 marker:text-text-3',
          ordered ? 'list-decimal' : 'list-disc'
        )}
      >
        {items.map((item, index) => (
          // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- the items are fixed text from the product definitions, never reordered or edited, and an ordered list's steps are identified by their position
          <li key={index}>{item}</li>
        ))}
      </ListTag>
    </div>
  )
}

/**
 * Name, version and licence, Release notes and the description. In a desktop
 * column (compact) Release notes moves under the description so the name keeps
 * one line.
 */
function ProductHead({ product, compact = false }: { product: Product; compact?: boolean }) {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2">
      <div
        className={cn(
          'col-span-2 text-2xl leading-8 font-semibold tracking-[-0.02em] text-foreground font-stretch-[112.5%] md:col-span-1',
          compact && 'xl:col-span-2'
        )}
      >
        {product.name}
      </div>
      <div className="col-start-1 row-start-2 flex flex-wrap items-center gap-2">
        <Badge variant="secondary" className="font-mono">
          v{product.version}
        </Badge>
        <Badge variant="outline" className="font-mono">
          {product.license}
        </Badge>
      </div>
      <div
        className={cn(
          'col-span-2 row-start-3 mt-1 text-sm leading-5 text-text-2',
          !compact && 'xl:text-base xl:leading-6'
        )}
      >
        {product.description}
      </div>
      <Button
        variant="outline"
        asChild
        className={cn(
          'col-start-2 row-start-2 max-md:h-11 md:row-span-2 md:row-start-1 md:self-start',
          compact && 'xl:col-start-1 xl:row-span-1 xl:row-start-4 xl:mt-1 xl:justify-self-start'
        )}
      >
        <a href={product.releaseUrl} target="_blank" rel="noopener noreferrer">
          <ExternalLink />
          Release notes
        </a>
      </Button>
    </div>
  )
}

function ProductFiles({
  product,
  primaryFirst = false,
}: {
  product: Product
  primaryFirst?: boolean
}) {
  const [selectedPlatform, setSelectedPlatform] = useState<Platform>(detectPlatform)

  if (product.downloads) {
    return (
      <Tabs
        value={selectedPlatform}
        onValueChange={(value) => setSelectedPlatform(value as Platform)}
        className="gap-0"
      >
        <TabsList className="h-11 w-full md:h-10 xl:h-9">
          {platformOrder.map((platform) => (
            <TabsTrigger key={platform} value={platform} className="flex-none">
              <PlatformLabel platform={platform} />
            </TabsTrigger>
          ))}
        </TabsList>

        {platformOrder.map((platform) => (
          <TabsContent key={platform} value={platform}>
            <DownloadTable
              items={product.downloads?.[platform] ?? []}
              version={product.version}
              primaryFirst={primaryFirst}
            />
          </TabsContent>
        ))}
      </Tabs>
    )
  }
  if (product.files) {
    return <DownloadTable items={product.files} version={product.version} ruleTop />
  }
  return null
}

function Checksums({ url }: { url: string }) {
  return (
    <p className="text-sm leading-5 text-text-2">
      To check a download, compare its checksum with{' '}
      <ExternalTextLink href={url}>SHA256SUMS.txt</ExternalTextLink>.
    </p>
  )
}

/**
 * OpenAlgo Desktop: the head, the download for this computer and what to know
 * at the left, the feature lists at the right, so the download sits in the
 * first screen.
 */
function DesktopProduct({ product }: { product: Product }) {
  return (
    <section
      id={product.id}
      className={cn(
        'grid scroll-mt-1 border-b border-line lg:grid-cols-[minmax(0,1fr)_26rem] xl:grid-cols-2',
        RULE
      )}
    >
      <div className={cn('flex min-w-0 flex-col gap-6 py-6 md:py-8 xl:py-10', INSET)}>
        <ProductHead product={product} />
        <ProductFiles product={product} primaryFirst />
        {product.notes && <ListBlock title="Good to know" items={product.notes} />}
        {product.checksumsUrl && <Checksums url={product.checksumsUrl} />}
      </div>
      <div
        className={cn(
          'flex min-w-0 flex-col gap-6 border-t border-line py-6 md:py-8 lg:border-t-0 lg:border-l xl:py-10',
          INSET,
          RULE
        )}
      >
        {product.sections.map((section) => (
          <ListBlock key={section.title} title={section.title} items={section.items} />
        ))}
      </div>
    </section>
  )
}

/**
 * A companion app. On desktops it is one of three columns and on phones one
 * stack: head, download, feature lists, then requirements, install steps and
 * notes. On a 1024 tablet it splits like OpenAlgo Desktop, the download and
 * the steps at the left, the lists and notes at the right; the two side
 * wrappers dissolve into the stack at the other widths, and order sets the
 * stack's sequence.
 */
function CompanionProduct({ product }: { product: Product }) {
  const side = 'contents lg:max-xl:flex lg:max-xl:min-w-0 lg:max-xl:flex-col lg:max-xl:gap-6'
  return (
    <section
      id={product.id}
      className={cn(
        TILE,
        'flex scroll-mt-1 flex-col gap-6 max-md:py-6 md:max-lg:py-8 xl:py-10',
        'lg:max-xl:grid lg:max-xl:grid-cols-[minmax(0,1fr)_26rem] lg:max-xl:gap-0'
      )}
    >
      <div className={cn(side, 'lg:max-xl:py-8')}>
        <div className={cn('order-1 flex flex-col gap-6', INSET)}>
          <ProductHead product={product} compact />
          <ProductFiles product={product} />
        </div>
        {(product.requirements || product.installSteps) && (
          <div className={cn('order-3 flex flex-col gap-6', INSET)}>
            {product.requirements && (
              <ListBlock title="Requirements" items={product.requirements} />
            )}
            {product.installSteps && (
              <ListBlock title="How to install" items={product.installSteps} ordered />
            )}
          </div>
        )}
      </div>
      <div className={cn(side, 'border-line lg:max-xl:border-l lg:max-xl:py-8', RULE)}>
        <div className={cn('order-2 flex flex-col gap-6', INSET)}>
          {product.sections.map((section) => (
            <ListBlock key={section.title} title={section.title} items={section.items} />
          ))}
        </div>
        {product.notes && (
          <ListBlock title="Good to know" items={product.notes} className={cn('order-4', INSET)} />
        )}
      </div>
    </section>
  )
}

export default function Download() {
  const [desktop, ...companions] = products

  return (
    <div className="flex min-h-screen flex-col bg-surface">
      <DraftTape className="sticky top-0 z-30" />

      <div
        className={cn(
          'grid gap-4 border-b border-line py-6 md:grid-cols-[minmax(0,1fr)_auto] md:gap-x-10 md:py-8 xl:grid-cols-2 xl:gap-x-12 xl:py-10',
          INSET,
          RULE
        )}
      >
        <h1 className={cn(DISPLAY, 'text-foreground md:col-span-2 xl:col-span-1')}>
          Download <span className="text-text-2">OpenAlgo</span>
        </h1>
        <p className="max-w-[45rem] text-sm leading-5 text-text-2 md:text-base md:leading-6 xl:col-start-2 xl:row-span-2 xl:row-start-1 xl:self-center">
          OpenAlgo Desktop runs the whole platform on your own computer. FastScalper, the Chrome
          Plugin and the Excel Add-in are companion apps that place orders through an OpenAlgo you
          already run, on your computer or on your server.
        </p>
        <nav
          aria-label="Downloads"
          className="grid grid-cols-2 gap-2 md:w-[26rem] md:self-center xl:col-start-1 xl:row-start-2 xl:flex xl:w-auto xl:flex-wrap"
        >
          {products.map((product) => (
            <Button
              key={product.id}
              variant="outline"
              asChild
              className="max-md:h-11 md:max-xl:h-9"
            >
              <a href={`#${product.id}`}>{product.name}</a>
            </Button>
          ))}
        </nav>
      </div>

      <div className={cn('border-b border-line py-6 md:py-8', INSET, RULE)}>
        <div className="mb-4 text-lg leading-7 font-semibold text-foreground">
          Ways to use OpenAlgo
        </div>
        <dl className="grid gap-x-8 gap-y-4 text-sm leading-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
          {WAYS_TO_USE.map((way) => (
            <div key={way.name} className="flex flex-col gap-1">
              <dt className="font-semibold text-foreground">{way.name}</dt>
              <dd className="text-text-2">{way.detail}</dd>
            </div>
          ))}
        </dl>
      </div>

      <DesktopProduct product={desktop} />

      <div
        className={cn(
          'grid gap-4 border-b border-line bg-canvas py-6 md:grid-cols-2 md:gap-x-10 md:py-8 xl:gap-x-12',
          INSET,
          RULE
        )}
      >
        <div className="flex flex-col gap-1">
          <div className="text-lg leading-7 font-semibold text-foreground">
            Before you use a companion app
          </div>
          <div className="text-sm leading-5 text-text-2">
            FastScalper, the Chrome Plugin and the Excel Add-in need these from your OpenAlgo.
            OpenAlgo Desktop needs none of them: it is OpenAlgo.
          </div>
        </div>
        <ol className="list-decimal space-y-1.5 pl-5 text-sm leading-5 text-text-2 marker:text-text-3">
          <li>OpenAlgo running, on this computer or on your server.</li>
          <li>
            An API key, from the{' '}
            <Link to="/apikey" className={TEXT_LINK}>
              API Key
            </Link>{' '}
            page.
          </li>
          <li>
            The host URL of your OpenAlgo, for example <Code>http://127.0.0.1:5000</Code>.
          </li>
          <li>Your broker logged in to OpenAlgo.</li>
        </ol>
      </div>

      <HairlineGrid className="xl:grid-cols-3">
        {companions.map((product) => (
          <CompanionProduct key={product.id} product={product} />
        ))}
      </HairlineGrid>
    </div>
  )
}
