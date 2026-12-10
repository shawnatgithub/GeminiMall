import { defineConfig } from '@playwright/test'

// Only disposable loopback services are allowed. Never reuse a business server.
const database = process.env.QUALIFICATION_DATABASE || 'sqlite'
if (!['sqlite', 'postgresql'].includes(database)) throw new Error('Unsupported qualification database')

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.js',
  testIgnore: '**/performance.spec.js',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  forbidOnly: !!process.env.CI,
  outputDir: './test-results',
  reporter: [['list'], ['html', { open: 'never' }], ['json', { outputFile: 'test-results/results.json' }]],
  use: {
    baseURL: 'http://127.0.0.1:5181',
    browserName: 'chromium',
    viewport: { width: 1440, height: 1000 },
    screenshot: 'only-on-failure',
    // Traces contain test-only credentials/network data; keep artifacts private.
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: `python -B ../backend/tests/qualification_server.py --port 8021 --database ${database}`,
      gracefulShutdown: { signal: 'SIGTERM', timeout: 10_000 },
      url: 'http://127.0.0.1:8021/api/health/live',
      reuseExistingServer: false,
      timeout: 90_000,
    },
    {
      command: 'npm run dev -- --host 127.0.0.1 --port 5181 --strictPort',
      url: 'http://127.0.0.1:5181',
      env: { CHOUKAI_API_TARGET: 'http://127.0.0.1:8021' },
      reuseExistingServer: false,
      timeout: 30_000,
    },
  ],
})
