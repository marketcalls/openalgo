import { Footer } from '@/components/layout/Footer'
import { HomeAi } from '@/components/public/HomeAi'
import { HomeDesks } from '@/components/public/HomeDesks'
import { HomeHero } from '@/components/public/HomeHero'
import { HomeIntegrations } from '@/components/public/HomeIntegrations'
import { PublicHeader } from '@/components/public/PublicHeader'

export default function Home() {
  return (
    <div className="flex min-h-screen flex-col bg-surface">
      <PublicHeader page="home" />
      <main className="flex-1">
        <HomeHero />
        <HomeIntegrations />
        <HomeDesks />
        <HomeAi />
      </main>
      <Footer />
    </div>
  )
}
