import path from 'path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'
import { chartNumbersInIndia } from './vite/chartNumbers'
import { dashboardNumbersInIndia } from './vite/dashboardNumbers'

export default defineConfig({
  plugins: [react(), dashboardNumbersInIndia(), chartNumbersInIndia()],
  oxc: {
    jsx: {
      runtime: 'automatic',
      importSource: 'react',
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.{test,spec}.{js,mjs,cjs,ts,mts,cts,jsx,tsx}'],
    exclude: ['node_modules', 'dist', '.idea', '.git', '.cache'],
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      exclude: [
        'node_modules/',
        'src/test/',
        '**/*.d.ts',
        '**/*.config.*',
        '**/types/*',
      ],
    },
    css: true,
    server: {
      deps: {
        inline: [/@openuidev[\\/](dashboard-library|react-components|intelligent-ui-library)/],
      },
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
      'us-atlas/states-10m.json': path.resolve(__dirname, './src/lib/agent/dashboardNoMaps.ts'),
      'world-atlas/countries-110m.json': path.resolve(
        __dirname,
        './src/lib/agent/dashboardNoMaps.ts'
      ),
    },
  },
})
