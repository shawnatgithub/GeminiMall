import { test, expect } from '@playwright/test'
import { summarizeTimings } from './metrics.js'

// This config always starts a new disposable loopback deployment; no external URL.
const baseURL = 'http://127.0.0.1:5181'
const count = Number(process.env.QUALIFICATION_CLIENTS || 50)
if (!Number.isInteger(count) || count < 2 || count > 50) throw new Error('Choose 2–50 qualification clients')
const field = (root, label) => root.locator('.md-field').filter({ hasText: label }).locator('input, textarea')
const layers = ['招商进度', 'TC 租户协调', '店铺工程条件', '查验整改']

async function signIn(page, number) {
  await page.goto(baseURL + '/login')
  await field(page, '账号').fill(`qa${String(number).padStart(2, '0')}`)
  await field(page, '密码').fill('Qualification-only-2026!')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('首次登录')
  await field(dialog, '当前密码').fill('Qualification-only-2026!')
  await field(dialog, '新密码（至少 8 位）').fill('Qualification-changed-2026!')
  await field(dialog, '确认新密码').fill('Qualification-changed-2026!')
  await dialog.getByRole('button', { name: '修改并进入' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.locator('.space-card').first()).toBeVisible()
  await expect(page.locator('.center__toolbar .stale-chip')).toHaveCount(0)
}

async function paintedAt(page) {
  return page.evaluate(() => new Promise(resolve => requestAnimationFrame(() =>
    requestAnimationFrame(() => resolve(performance.timeOrigin + performance.now())))))
}

async function observeName(page, name) {
  const handle = await page.waitForFunction(value =>
    document.querySelector('.detail__name')?.textContent === value
      && !document.querySelector('.center__toolbar .stale-chip'), name, { timeout: 60_000 })
  await handle.dispose()
  // The header is derived from the refreshed map state. Wait through painting,
  // not merely the HTTP response or the outbox notification.
  return paintedAt(page)
}

test(`${count} simultaneous browser clients: cold display and committed-change redraw`, async ({ browser }, testInfo) => {
  const clients = []
  const failures = []
  const requests = []
  const initial = [], updates = []
  try {
    for (let number = 1; number <= count; number++) {
      const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
      const page = await context.newPage()
      page.on('pageerror', () => failures.push('browser_error'))
      page.on('response', response => { if (response.status() >= 500) failures.push('http_5xx') })
      page.on('requestfinished', request => {
        const url = new URL(request.url())
        if (!url.pathname.startsWith('/api/') || url.pathname === '/api/collaboration/events') return
        const timing = request.timing()
        requests.push({ client: number, method: request.method(),
          route: url.pathname.replace(/[a-f0-9]{8}-[a-f0-9-]{27,}/gi, ':id'),
          start_ms: timing.startTime, request_ms: timing.requestStart,
          response_ms: timing.responseStart, end_ms: timing.responseEnd })
      })
      clients.push({ context, page })
    }
    // Authentication/setup is outside measurement; each client uses ordinary UI.
    for (let offset = 0; offset < clients.length; offset += 5) {
      await Promise.all(clients.slice(offset, offset + 5).map(({ page }, index) => signIn(page, offset + index + 1)))
    }
    const floorShops = await clients[0].page.locator('path.space[data-space-uid]').count()
    expect(floorShops).toBeGreaterThan(0)
    for (const { context, page } of clients) {
      const cdp = await context.newCDPSession(page)
      await cdp.send('Network.enable')
      await cdp.send('Network.setCacheDisabled', { cacheDisabled: true })
    }
    // All clients reload concurrently, with cold HTTP caches and empty in-memory
    // application state. The API process remains warm; record that limitation.
    for (let round = 0; round < 3; round++) {
      initial.push(...await Promise.all(clients.map(async ({ page }) => {
        await page.reload({ waitUntil: 'domcontentloaded' })
        const ready = await page.waitForFunction(expected =>
          document.querySelectorAll('path.space[data-space-uid]').length === expected
          && document.querySelectorAll('.space-card').length === expected
          && !document.querySelector('.center__toolbar .stale-chip'), floorShops, { timeout: 60_000 })
        await ready.dispose()
        const origin = await page.evaluate(() => performance.timeOrigin)
        return (await paintedAt(page)) - origin
      })))
    }
    await Promise.all(clients.map(async ({ page }, index) => {
      await page.getByRole('tab', { name: layers[index % layers.length], exact: true }).click()
      await page.locator('.space-card').first().click()
      await expect(page.locator('.detail__code')).toBeVisible()
    }))
    const code = await clients[0].page.locator('.detail__code').innerText()
    for (const { page } of clients) await expect(page.locator('.detail__code')).toHaveText(code)
    for (let round = 0; round < 5; round++) {
      const writer = clients[round % clients.length].page
      await writer.getByTitle('编辑铺位', { exact: true }).click()
      const dialog = writer.getByRole('dialog')
      await expect(dialog).toContainText('You own editing')
      const name = `Load redraw sample ${round + 1}`
      await field(dialog, '铺位名称').fill(name)
      const observed = Promise.all(clients.map(({ page }) => observeName(page, name)))
      // Attach a rejection handler while the mutation is in flight.
      observed.catch(() => {})
      const responsePromise = writer.waitForResponse(response => response.request().method() === 'PATCH'
        && /\/api\/spaces\/[^/]+$/.test(new URL(response.url()).pathname))
      await dialog.getByRole('button', { name: '保存', exact: true }).click()
      const response = await responsePromise
      expect(response.status()).toBe(200)
      await response.finished()
      const timing = response.request().timing()
      expect(timing.requestStart).toBeGreaterThanOrEqual(0)
      // Client request dispatch precedes DB commit: a conservative upper bound
      // for commit-to-paint, without assuming server/browser clocks are aligned.
      const start = timing.startTime + timing.requestStart
      updates.push(...(await observed).map(at => at - start))
    }
    const report = {
      clients: count, shops: Number(process.env.QUALIFICATION_SHOPS || 97),
      database: process.env.QUALIFICATION_DATABASE || 'sqlite', frontend: 'production-build-vite-preview',
      initial_display: summarizeTimings(initial), save_request_to_paint: summarizeTimings(updates),
      raw_ms: { initial_display: initial, save_request_to_paint: updates },
      errors: failures.length, fifty_client_run: count === 50, production_acceptance: false,
      limitations: ['Warm API process; browser HTTP caches disabled',
        'Update measurement conservatively includes pre-commit request time',
        'One load-generator host; not Nginx/company Wi-Fi/physical-device acceptance'],
    }
    await testInfo.attach('browser-performance.json', { body: Buffer.from(JSON.stringify(report, null, 2)), contentType: 'application/json' })
    const screenshot = testInfo.outputPath('load-evidence.png')
    await clients[0].page.screenshot({ path: screenshot, fullPage: true })
    await testInfo.attach('load-evidence', { path: screenshot, contentType: 'image/png' })
    console.log(JSON.stringify({ ...report, raw_ms: undefined }))
    expect(failures).toEqual([])
    expect(report.initial_display.p95_ms).toBeLessThanOrEqual(3000)
    expect(report.save_request_to_paint.p95_ms).toBeLessThanOrEqual(3000)
  } finally {
    // Preserve partial evidence on failure, without URLs, credentials or bodies.
    const firstSave = requests.find(request => request.method === 'PATCH')?.start_ms
    const groups = Object.groupBy(requests.filter(request => request.start_ms >= firstSave
      && request.end_ms >= 0), request => `${request.method} ${request.route}`)
    console.log(JSON.stringify({ network_after_first_save: Object.fromEntries(Object.entries(groups)
      .map(([route, rows]) => [route, summarizeTimings(rows.map(row => row.end_ms))])) }))
    await testInfo.attach('network-timings.json', {
      body: Buffer.from(JSON.stringify({ requests, initial, updates })), contentType: 'application/json' })
    await Promise.all(clients.map(({ context }) => context.close()))
  }
})
