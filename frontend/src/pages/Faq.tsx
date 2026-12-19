import { BookOpen, Github, type LucideIcon, MessageCircle } from 'lucide-react'
import { Footer } from '@/components/layout/Footer'
import { HairlineGrid } from '@/components/public/HairlineGrid'
import { PublicHeader } from '@/components/public/PublicHeader'
import {
  DISPLAY,
  GUTTER,
  ICON_BOX,
  RULE,
  SECTION_Y,
  TILE,
  TITLE_LARGE,
} from '@/components/public/publicStyles'
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

const faqData = [
  {
    category: 'General',
    description: 'Basic information about OpenAlgo',
    questions: [
      {
        question: 'What is OpenAlgo?',
        answer:
          'OpenAlgo is an open-source, self-hosted trading ecosystem that provides a unified API layer across 40 broker plugins, Indian brokers and crypto exchanges alike. It enables seamless integration with TradingView, Amibroker, Excel, Python, AI assistants through MCP, and coding agents such as Claude Code, Codex, Antigravity and OpenCode, allowing traders to automate their trading strategies without being locked into a single broker.',
      },
      {
        question: 'Which brokers are supported?',
        answer:
          'OpenAlgo supports 40 broker plugins: 5 Paisa, 5 Paisa (XTS), Alice Blue, Angel One, Arrow, CoinDCX, CompositEdge, Definedge, Delta Exchange, Dhan, Dhan (Sandbox), Firstock, Flattrade, Fyers, Groww, HDFC Securities, HDFC Sky, Ibulls, IIFL, IIFL Capital, IndMoney, JainamXts, Kotak Securities, Motilal Oswal, mStock by Mirae Asset, Nubra, Nuvama, Paytm Money, Pocketful, RMoney, Rupeezy, Sahi, Samco, Shoonya (Finvasia), TradeSmart, Tradejini, Upstox, Wisdom Capital, Zebu and Zerodha. CoinDCX and Delta Exchange are crypto exchanges; the rest are Indian brokers. New brokers are being added regularly.',
      },
      {
        question: 'What are the system requirements?',
        answer:
          'OpenAlgo requires Python 3.12 or higher and Node.js 20+ for the frontend. It runs on Windows, macOS, and Linux. For optimal performance, we recommend at least 4GB RAM and a stable internet connection. The application uses SQLite by default, making it lightweight and easy to deploy.',
      },
      {
        question: 'Where can I host OpenAlgo?',
        answer:
          'OpenAlgo can be hosted locally on your personal computer, on a VPS (Virtual Private Server), or in the cloud. Popular options include AWS, Google Cloud, DigitalOcean, or any Linux VPS provider. For Indian traders, hosting on an Indian VPS ensures low latency connections to broker servers.',
      },
    ],
  },
  {
    category: 'Costs & Security',
    description: 'Pricing, security, and compliance details',
    questions: [
      {
        question: 'What are the costs involved?',
        answer:
          'OpenAlgo is completely free and open-source under the AGPL license. There are no licensing fees, subscription costs, or hidden charges. You only pay for your hosting infrastructure (if using cloud/VPS) and standard brokerage charges from your broker. Self-hosting on your own computer is completely free.',
      },
      {
        question: 'How secure is OpenAlgo?',
        answer:
          'Security is a top priority. OpenAlgo stores API credentials locally on your machine with encryption. It uses HTTPS for all communications, implements CSRF protection, rate limiting, and secure session management. Since it runs on your own infrastructure, you have complete control over your data. We recommend using strong passwords and enabling 2FA where available.',
      },
      {
        question: 'Why do I need to login daily?',
        answer:
          'Daily login is required by Indian brokers for security compliance. Broker sessions typically expire at the end of each trading day or after a set period (usually around 3 AM IST). This is a regulatory requirement, not an OpenAlgo limitation. The platform makes re-authentication quick and easy with TOTP support for most brokers.',
      },
    ],
  },
  {
    category: 'Features & Integration',
    description: 'Platform capabilities and integrations',
    questions: [
      {
        question: 'Which platforms can I integrate with OpenAlgo?',
        answer:
          'OpenAlgo integrates with TradingView (via webhooks), Amibroker (via AFL), GoCharting, ChartInk, MetaTrader, Excel, Google Sheets, Python, Node.js, Go, N8N, and any platform that can send HTTP webhooks. You can also use the REST API directly from any programming language.',
      },
      {
        question: 'Does OpenAlgo support sandbox trading?',
        answer:
          'Yes! OpenAlgo includes an Analyzer/Sandbox mode with sandbox capital of Rs. 1 Crore. This allows you to test strategies in a realistic environment with proper margin calculations, auto square-off at exchange timings, and complete isolation from live trading. Perfect for testing before going live.',
      },
      {
        question: 'Can I run multiple strategies simultaneously?',
        answer:
          'Yes, OpenAlgo supports running multiple strategies simultaneously. You can create different webhook endpoints for different strategies, manage them independently, and monitor their performance through the dashboard. The Action Center allows you to control execution modes for each strategy.',
      },
      {
        question: 'Does OpenAlgo provide real-time market data?',
        answer:
          'Yes, OpenAlgo includes a unified WebSocket server that streams real-time market data from your broker. This data is used for live position tracking, P&L updates, and can be accessed by your strategies. The data is normalized across all brokers for consistent handling.',
      },
    ],
  },
  {
    category: 'Licensing & Usage',
    description: 'License terms and usage guidelines',
    questions: [
      {
        question: 'Can I use OpenAlgo for my proprietary trading strategies?',
        answer:
          'Yes, you can use OpenAlgo for your personal or proprietary trading strategies. The AGPL license allows free use for personal trading. However, if you modify OpenAlgo and provide it as a service to others, you must make your modifications open source.',
      },
      {
        question: 'Can I rebrand OpenAlgo for commercial use?',
        answer:
          'Under the AGPL license, you can modify OpenAlgo, but any derivative work must also be open source and credit the original project. For commercial licensing options that allow rebranding without open-source requirements, please contact the OpenAlgo team.',
      },
      {
        question: 'Can I charge others for using my OpenAlgo setup?',
        answer:
          'If you provide OpenAlgo as a service to others (even if modified), the AGPL license requires you to share your source code. For commercial service offerings without this requirement, commercial licensing options are available.',
      },
      {
        question: 'Can I use OpenAlgo with AI agents?',
        answer:
          'Yes. The built-in Agent runs on the coding agents you already use: Claude Code, Codex, Antigravity, OpenCode and Grok Build, or on an API model of your choice. The OpenAlgo MCP server connects Claude, Cursor, Windsurf and ChatGPT to your account, and the REST API works from any assistant, chatbot or automated system.',
      },
    ],
  },
]

const HELP: { icon: LucideIcon; title: string; text: string; action: string; href: string }[] = [
  {
    icon: BookOpen,
    title: 'Documentation',
    text: 'Comprehensive guides and API references',
    action: 'Read Docs',
    href: 'https://docs.openalgo.in',
  },
  {
    icon: MessageCircle,
    title: 'Discord Community',
    text: 'Join our active community for support',
    action: 'Join Discord',
    href: 'https://openalgo.in/discord',
  },
  {
    icon: Github,
    title: 'GitHub',
    text: 'Report issues or contribute to the project',
    action: 'View GitHub',
    href: 'https://github.com/marketcalls/openalgo',
  },
]

export default function Faq() {
  return (
    <div className="flex min-h-screen flex-col bg-surface">
      <PublicHeader page="faq" />

      <main className="flex-1">
        <div className={cn('border-b border-line', GUTTER, SECTION_Y, RULE)}>
          <h1 className={cn(DISPLAY, 'mb-2 text-foreground md:mb-3')}>
            Frequently Asked Questions
          </h1>
          <p className="text-sm leading-5 text-text-2 md:text-base md:leading-6">
            Find answers to common questions about OpenAlgo, its features, security, and licensing.
          </p>
        </div>

        {/* Four short lists side by side from 768, so every question shows without scrolling. */}
        <HairlineGrid className="md:grid-cols-2">
          {faqData.map((category) => (
            <div key={category.category} className={cn(TILE, 'flex flex-col')}>
              <div
                className={cn(
                  'border-b border-line bg-canvas py-4 md:bg-transparent md:py-5 xl:py-6',
                  GUTTER,
                  RULE
                )}
              >
                <div className="text-lg leading-7 font-semibold text-foreground">
                  {category.category}
                </div>
                <div className="text-sm leading-5 text-text-2">{category.description}</div>
              </div>
              {/* The last row's rule lands on the tile's own, so a full column shows one line. */}
              <Accordion type="single" collapsible className="-mb-px w-full">
                {category.questions.map((faq, index) => (
                  <AccordionItem
                    key={faq.question}
                    value={`${category.category}-${index}`}
                    className="relative last:border-b data-[state=open]:before:absolute data-[state=open]:before:inset-y-0 data-[state=open]:before:left-0 data-[state=open]:before:w-0.5 data-[state=open]:before:bg-brand"
                  >
                    <AccordionTrigger
                      className={cn(
                        'min-h-14 rounded-none text-left text-base leading-6 focus-visible:-outline-offset-2 md:max-xl:min-h-12 md:max-xl:text-sm md:max-xl:leading-5',
                        GUTTER
                      )}
                    >
                      {faq.question}
                    </AccordionTrigger>
                    <AccordionContent
                      className={cn('max-w-[45rem] xl:text-base xl:leading-6', GUTTER)}
                    >
                      {faq.answer}
                    </AccordionContent>
                  </AccordionItem>
                ))}
              </Accordion>
            </div>
          ))}
        </HairlineGrid>

        <div
          className={cn('border-b border-line pt-8 pb-6 md:pt-10 md:pb-8 xl:pt-12', GUTTER, RULE)}
        >
          <h2 className={cn(TITLE_LARGE, 'text-foreground')}>Need More Help?</h2>
        </div>
        <HairlineGrid className="md:grid-cols-3">
          {HELP.map((help) => (
            <div
              key={help.title}
              className={cn(
                TILE,
                'grid grid-cols-[auto_1fr] gap-x-4 gap-y-4 py-6 md:flex md:flex-col md:items-start md:gap-0 xl:py-8',
                GUTTER
              )}
            >
              <div className={cn(ICON_BOX, 'md:mb-6')}>
                <help.icon aria-hidden="true" className="size-4" />
              </div>
              <div className="min-w-0 md:mb-4">
                <div className="text-base leading-6 font-semibold text-foreground md:text-lg md:leading-7">
                  {help.title}
                </div>
                <p className="text-sm leading-5 text-text-2">{help.text}</p>
              </div>
              <Button
                variant="outline"
                asChild
                className="col-span-2 max-md:h-11 max-md:w-full md:max-xl:h-9"
              >
                <a href={help.href} target="_blank" rel="noopener noreferrer">
                  {help.action}
                </a>
              </Button>
            </div>
          ))}
        </HairlineGrid>
      </main>

      <Footer />
    </div>
  )
}
