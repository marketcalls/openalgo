import { Apple, Circle, Download as DownloadIcon, ExternalLink, Monitor } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link } from 'react-router'
import { Footer } from '@/components/layout/Footer'
import { PublicHeader } from '@/components/public/PublicHeader'
import { DISPLAY, RULE, TEXT_LINK } from '@/components/public/publicStyles'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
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

const OPENALGO_DESKTOP_VERSION = '1.0.13'
const openalgoDesktopBase = `https://github.com/marketcalls/openalgo-desktop/releases/download/v${OPENALGO_DESKTOP_VERSION}`
const openalgoDesktopFile = (suffix: string) =>
  `${openalgoDesktopBase}/OpenAlgo.Desktop_${OPENALGO_DESKTOP_VERSION}_${suffix}`

const FASTSCALPER_VERSION = '0.1.1'
const fastscalperBase = `https://github.com/marketcalls/fastscalper-tauri/releases/download/v${FASTSCALPER_VERSION}`
const fastscalperFile = (suffix: string) =>
  `${fastscalperBase}/FastScalper_${FASTSCALPER_VERSION}_${suffix}`
const fastscalperRpm = (arch: string) =>
  `${fastscalperBase}/FastScalper-${FASTSCALPER_VERSION}-1.${arch}.rpm`

const CHROME_PLUGIN_VERSION = '2.0.1'
const chromePluginZip = `openalgo-chrome-v${CHROME_PLUGIN_VERSION}.zip`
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
        {
          platform: 'Windows 11 on ARM (ARM64)',
          url: openalgoDesktopFile('arm64-setup.exe'),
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
          'Flow, the no-code workflow builder.',
          'Charting terminal and scalping terminal.',
          'Options tools: option chain, Greeks, OI tracker, strategy builder and more.',
          'Sandbox mode (analyzer mode), with brokerage and statutory charges, for trying a strategy without real orders.',
          'Sign-in with a code for the OpenAlgo phone and TV apps.',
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
          platform: 'Windows 10 / 11 (x64)',
          url: fastscalperFile('x64-setup.exe'),
          label: 'Download EXE',
        },
        {
          platform: 'Windows, for all users or managed installs (MSI)',
          url: fastscalperFile('x64_en-US.msi'),
          label: 'Download MSI',
        },
      ],
      mac: [
        {
          platform: 'macOS Apple Silicon (M1 and later)',
          url: fastscalperFile('aarch64.dmg'),
          label: 'Download DMG',
        },
        {
          platform: 'macOS Intel',
          url: fastscalperFile('x64.dmg'),
          label: 'Download DMG',
        },
      ],
      linux: [
        {
          platform: 'Ubuntu / Debian x64',
          url: fastscalperFile('amd64.deb'),
          label: 'Download DEB',
        },
        {
          platform: 'Ubuntu / Debian ARM64',
          url: fastscalperFile('arm64.deb'),
          label: 'Download DEB',
        },
        {
          platform: 'Fedora / Red Hat x64',
          url: fastscalperRpm('x86_64'),
          label: 'Download RPM',
        },
        {
          platform: 'Fedora / Red Hat ARM64',
          url: fastscalperRpm('aarch64'),
          label: 'Download RPM',
        },
        {
          platform: 'AppImage x64',
          url: fastscalperFile('amd64.AppImage'),
          label: 'Download AppImage',
        },
        {
          platform: 'AppImage ARM64',
          url: fastscalperFile('aarch64.AppImage'),
          label: 'Download AppImage',
        },
      ],
    },
    sections: [
      {
        title: 'Trading',
        items: [
          'One-click Long Entry, Long Exit, Short Entry and Short Exit (LE, LX, SE, SX).',
          'Each order is a market order placed through your OpenAlgo.',
          'CNC, MIS and NRML products.',
          'Voice alerts confirm each order, if you turn them on.',
        ],
      },
      {
        title: 'Settings',
        items: [
          'API key and host URL of your OpenAlgo, with a button to test the connection.',
          'Exchange and product.',
          'Settings are kept between sessions.',
        ],
      },
      {
        title: 'Platforms',
        items: [
          'Windows 10 and 11.',
          'Apple Silicon and Intel Macs, macOS 10.15 or later.',
          'Ubuntu, Debian, Fedora and other Linux, on x64 or ARM.',
        ],
      },
    ],
    notes: [
      'The installers are not code-signed yet, so Windows and macOS show a warning the first time the app is opened. The release notes say how to open it.',
      'If the network fails during an order, FastScalper does not send it again. Check the order book before you try again.',
      'Upgrading from 0.1.0? If Settings opens empty, enter your host URL and API key once, then check the exchange and product.',
    ],
  },
  {
    id: 'chrome-plugin',
    name: 'Chrome Plugin',
    version: CHROME_PLUGIN_VERSION,
    license: 'MIT',
    description:
      'Trade from your browser. The extension adds a small bar of LE, LX, SE and SX buttons to the web pages you choose and a trading panel to the Chrome toolbar, and sends each order to your OpenAlgo.',
    releaseUrl: `https://github.com/marketcalls/openalgo-chrome/releases/tag/v${CHROME_PLUGIN_VERSION}`,
    files: [
      {
        platform: 'Chrome extension (Windows, macOS, Linux)',
        url: `https://github.com/marketcalls/openalgo-chrome/releases/download/v${CHROME_PLUGIN_VERSION}/${chromePluginZip}`,
        label: 'Download ZIP',
      },
    ],
    sections: [
      {
        title: 'What it does',
        items: [
          'Long Entry, Long Exit, Short Entry and Short Exit buttons on every site, on the sites you pick, or nowhere.',
          'Options: buy or write calls and puts at the money, in or out of the money, and close exactly the contracts it opened.',
          'A toolbar panel with the live price and your net position, and buttons to close all positions or cancel all orders.',
          'Live prices, and an alert when one of its orders fills or is rejected.',
        ],
      },
      {
        title: 'Settings',
        items: [
          'Host URL and API key of your OpenAlgo, with a connection test that shows Sandbox or Live.',
          'Symbol, exchange, product and quantity.',
          'An optional second click to confirm each order.',
        ],
      },
      {
        title: 'Safety',
        items: [
          'The API key stays inside the extension and never reaches a web page.',
          'A web page cannot press its buttons for you.',
        ],
      },
    ],
    installSteps: [
      <>
        Download <Code>{chromePluginZip}</Code> and unzip it.
      </>,
      <>
        Open <Code>chrome://extensions</Code> in Chrome.
      </>,
      'Turn on Developer mode, at the top right.',
      'Click Load unpacked and select the unzipped folder.',
      'The settings page opens: enter the host URL and API key, test the connection and save.',
    ],
    notes: [
      'The extension is not on the Chrome Web Store yet, which is why it is loaded with Developer mode.',
      'Needs Chrome 116 or later.',
      'Upgrading from 1.x? Replace the old version, or reload its card after replacing its files. Your settings carry over.',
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
}: {
  items: DownloadItem[]
  version: string
  /** The first row is the page's one primary: OpenAlgo Desktop for this computer. */
  primaryFirst?: boolean
}) {
  return (
    <div className={cn('border border-line', RULE)}>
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
}: {
  title: string
  items: ReactNode[]
  ordered?: boolean
}) {
  const ListTag = ordered ? 'ol' : 'ul'
  return (
    <div className="space-y-2">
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

// One card per app, one after another, as the page was laid out before v3: the
// head with Release notes, the feature lists, requirements and install steps,
// the files for this computer's system, then what to know.
function ProductDownloads({
  product,
  primaryFirst = false,
}: {
  product: Product
  primaryFirst?: boolean
}) {
  const [selectedPlatform, setSelectedPlatform] = useState<Platform>(detectPlatform)

  // The jump links land each card clear of the sticky header (56, 60 with the Analyzer tape).
  return (
    <Card id={product.id} className="scroll-mt-24">
      <div
        className={cn(
          'flex flex-col gap-3 border-b border-line p-4 sm:flex-row sm:items-start sm:justify-between md:p-6',
          RULE
        )}
      >
        <div className="flex min-w-0 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-2xl leading-8 font-semibold tracking-[-0.02em] text-foreground font-stretch-[112.5%]">
              {product.name}
            </h2>
            <Badge variant="secondary" className="font-mono">
              v{product.version}
            </Badge>
            <Badge variant="outline" className="font-mono">
              {product.license}
            </Badge>
          </div>
          <p className="text-sm leading-5 text-text-2">{product.description}</p>
        </div>
        <Button variant="outline" asChild className="shrink-0 self-start max-md:h-11">
          <a href={product.releaseUrl} target="_blank" rel="noopener noreferrer">
            <ExternalLink />
            Release notes
          </a>
        </Button>
      </div>

      <div className="flex flex-col gap-6 p-4 md:p-6">
        <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {product.sections.map((section) => (
            <ListBlock key={section.title} title={section.title} items={section.items} />
          ))}
        </div>

        {(product.requirements || product.installSteps) && (
          <div className="grid gap-6 sm:grid-cols-2">
            {product.requirements && (
              <ListBlock title="Requirements" items={product.requirements} />
            )}
            {product.installSteps && (
              <ListBlock title="How to install" items={product.installSteps} ordered />
            )}
          </div>
        )}

        {product.downloads && (
          <Tabs
            value={selectedPlatform}
            onValueChange={(value) => setSelectedPlatform(value as Platform)}
            className="gap-3"
          >
            <TabsList className="h-11 w-full md:h-10 xl:h-9">
              {platformOrder.map((platform) => (
                <TabsTrigger key={platform} value={platform}>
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
        )}

        {product.files && <DownloadTable items={product.files} version={product.version} />}

        {product.notes && <ListBlock title="Good to know" items={product.notes} />}

        {product.checksumsUrl && (
          <p className="text-sm leading-5 text-text-2">
            To check a download, compare its checksum with{' '}
            <ExternalTextLink href={product.checksumsUrl}>SHA256SUMS.txt</ExternalTextLink>.
          </p>
        )}
      </div>
    </Card>
  )
}

export default function Download() {
  const [desktop, ...companions] = products

  return (
    <div className="flex min-h-screen flex-col bg-surface">
      <PublicHeader page="download" />

      {/* A centred column, as the page was before v3, by the owner's choice. */}
      <main className="mx-auto w-full max-w-4xl px-4 py-8 md:px-6 md:py-12">
        <h1 className={cn(DISPLAY, 'mb-3 text-center text-foreground')}>
          Download <span className="text-text-2">OpenAlgo</span>
        </h1>
        <p className="mx-auto mb-6 max-w-2xl text-center text-sm leading-5 text-text-2 md:text-base md:leading-6">
          OpenAlgo Desktop runs the whole platform on your own computer. FastScalper, the Chrome
          Plugin and the Excel Add-in are companion apps that place orders through an OpenAlgo you
          already run, on your computer or on your server.
        </p>

        <nav
          aria-label="Downloads"
          className="mb-8 grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:justify-center"
        >
          {products.map((product) => (
            <Button key={product.id} variant="outline" asChild className="max-md:h-11">
              <a href={`#${product.id}`}>{product.name}</a>
            </Button>
          ))}
        </nav>

        <div className="flex flex-col gap-8">
          <Card className="gap-4 p-4 md:p-6">
            <div className="text-lg leading-7 font-semibold text-foreground">
              Ways to use OpenAlgo
            </div>
            <dl className="grid gap-x-8 gap-y-4 text-sm leading-5 sm:grid-cols-2 lg:grid-cols-3">
              {WAYS_TO_USE.map((way) => (
                <div key={way.name} className="flex flex-col gap-1">
                  <dt className="font-semibold text-foreground">{way.name}</dt>
                  <dd className="text-text-2">{way.detail}</dd>
                </div>
              ))}
            </dl>
          </Card>

          <ProductDownloads product={desktop} primaryFirst />

          <Card className="gap-4 border-dashed p-4 md:p-6">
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
          </Card>

          {companions.map((product) => (
            <ProductDownloads key={product.id} product={product} />
          ))}
        </div>
      </main>
      <Footer />
    </div>
  )
}
