import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router'
import { PageHeader } from '@/components/ui/page-header'
import { tools } from '@/lib/tools'

export default function Tools() {
  return (
    <div data-page-flush className="flex flex-col">
      <PageHeader
        title="Tools"
        description="Analytical tools for options trading and market analysis"
        className="max-md:[&_[data-slot=page-header-title]]:sr-only max-md:[&_[data-slot=page-header-description]]:whitespace-normal"
      />

      {/* Tiles on hairlines: the registry's order, read across the rows. */}
      <div className="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-4">
        {tools.map((tool) => (
          <Link
            key={tool.href}
            to={tool.href}
            className="group border-line flex min-h-24 flex-col gap-2 border-b p-3 transition-colors duration-120 ease-out [--tw-border-style:var(--rule-style)] hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none md:min-h-38 md:border-r md:[&:nth-child(3n)]:border-r-0 xl:min-h-37 xl:p-4 xl:[&:nth-child(3n)]:border-r xl:[&:nth-child(4n)]:border-r-0"
          >
            <div className="flex items-center gap-3">
              <span className="bg-raised text-text-2 group-hover:bg-pressed inline-flex size-7 shrink-0 items-center justify-center rounded-md font-mono text-xs">
                {tool.title
                  .split(' ')
                  .map((w) => w[0])
                  .join('')}
              </span>
              <div className="text-foreground min-w-0 flex-1 text-sm leading-5 font-semibold">
                {tool.title}
              </div>
              <ArrowRight className="text-text-3 group-hover:text-foreground size-4 shrink-0 transition-colors" />
            </div>
            <div className="text-text-2 text-xs leading-4">{tool.description}</div>
            <div className="text-text-3 mt-auto pt-1 text-xs leading-4">
              Click to open {tool.title}
            </div>
          </Link>
        ))}
      </div>
    </div>
  )
}
