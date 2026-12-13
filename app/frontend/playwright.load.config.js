import { defineConfig } from '@playwright/test'
import base from './playwright.config.js'

const shops = Number(process.env.QUALIFICATION_SHOPS || 97)
if (![97, 194].includes(shops)) throw new Error('Load qualification requires 97 or 194 shops')

export default defineConfig({
  ...base,
  testMatch: '**/performance.spec.js',
  testIgnore: [],
  timeout: 600_000,
  outputDir: `./test-results/load/${shops}`,
  reporter: [['list'], ['json', { outputFile: `test-results/load/${shops}/results.json` }]],
  // Tracing 50 clients distorts timings. Explicit evidence is attached by the test.
  use: { ...base.use, trace: 'off' },
  webServer: [
    { ...base.webServer[0], command: base.webServer[0].command + ` --shops ${shops} --load-data`, timeout: 180_000 },
    { ...base.webServer[1], command: 'npm run serve:qualification', timeout: 90_000 },
  ],
})
