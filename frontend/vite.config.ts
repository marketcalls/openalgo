import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'path'
import { chartNumbersInIndia } from './vite/chartNumbers'
import { dashboardNumbersInIndia } from './vite/dashboardNumbers'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    dashboardNumbersInIndia(),
    chartNumbersInIndia(),
    // No build-time compression plugin. The .br/.gz variants it used to emit
    // were force-committed with frontend/dist/ by CI, and because compressed
    // output can be neither deflated nor delta-compressed by git, they grew
    // into two thirds of the repository history and tripled clone times.
    // utils/precompress_assets.py regenerates the gzip variants at app
    // startup instead, from the tracked raw assets, in about 30ms once warm.
  ],
  // plotly.js-dist-min's UMD wrapper has an unguarded `global.matchMedia`
  // reference. Vite 8 no longer shims Node's `global` in the browser, so the
  // /tools pages that load Plotly (StrategyBuilder, MaxPain, OI Tracker, etc.)
  // threw "global is not defined". Map `global` to the browser `globalThis`.
  define: {
    global: 'globalThis',
  },
  // Vite 8 pre-bundles dependencies for its dev server without running plugin
  // transforms on them, so the dashboard library would skip its locale switch,
  // and react-components' charts get theirs from the pre-bundling plugins. An
  // excluded package's own dependencies are not discovered, so recharts is
  // named, else react-redux inside it loads a CommonJS shim the browser cannot.
  optimizeDeps: {
    exclude: ['@openuidev/dashboard-library'],
    include: ['@openuidev/dashboard-library > recharts'],
    rolldownOptions: {
      plugins: [chartNumbersInIndia()],
    },
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
      '@openuidev/devtools': path.resolve(__dirname, './src/lib/agent/openuiDevtoolsStub.ts'),
      'lucide-react/dynamicIconImports.mjs': path.resolve(
        __dirname,
        './src/lib/agent/viewIcons.ts'
      ),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:5000',
        changeOrigin: true,
      },
      '/socket.io': {
        target: 'http://localhost:5000',
        ws: true,
      },
      '/auth': {
        target: 'http://localhost:5000',
        changeOrigin: true,
      },
      '/updates': {
        target: 'http://localhost:5000',
        changeOrigin: true,
      },
      // User indicator modules are served by Flask from strategies/indicators,
      // never bundled, so the dev server has to pass them through too.
      '/custom-indicators': {
        target: 'http://localhost:5000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    // Plotly core can legitimately produce a large shared chart chunk.
    // Keep the limit high enough for that known vendor cost while still
    // flagging any new app-code chunk that drifts above 1MB.
    chunkSizeWarningLimit: 1100,
    rollupOptions: {
      output: {
        // Split the stable framework libs into their own long-cached chunk
        // so an app-code change doesn't bust react/router/query for returning
        // users, and the browser can fetch vendor + page chunks in parallel.
        // Vite already splits the heavy charting libs (plotly, openalgo-charts)
        // automatically. An icon that several pages use would be a chunk of its
        // own, over a hundred of a few hundred bytes each, so those share one.
        // The first group to match a module keeps it, with what it imports.
        codeSplitting: {
          groups: [
            {
              name: 'react-vendor',
              test: /[\\/]node_modules[\\/](react|react-dom|react-router|react-router-dom|scheduler)[\\/]/,
            },
            { name: 'tanstack', test: /tanstack[\\/]react-query/ },
            { name: 'icons', test: /[\\/]node_modules[\\/]lucide-react[\\/]/, minShareCount: 2 },
          ],
        },
      },
    },
  },
})
