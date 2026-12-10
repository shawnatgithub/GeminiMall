import { test, expect } from '@playwright/test'

const initialPassword = 'Qualification-only-2026!'
const changedPassword = 'Qualification-changed-2026!'
const baseURL = 'http://127.0.0.1:5181'
const field = (root, label) => root.locator('.md-field').filter({ hasText: label }).locator('input, textarea')
const dialog = page => page.getByRole('dialog')

async function login(page, account, changed = false) {
  await page.goto(baseURL + '/login')
  await field(page, '账号').fill(account)
  await field(page, '密码').fill(changed ? changedPassword : initialPassword)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  if (!changed) {
    await expect(dialog(page)).toContainText('首次登录')
    await field(dialog(page), '当前密码').fill(initialPassword)
    await field(dialog(page), '新密码（至少 8 位）').fill(changedPassword)
    await field(dialog(page), '确认新密码').fill(changedPassword)
    await dialog(page).getByRole('button', { name: '修改并进入' }).click()
  }
  await expect(dialog(page)).toHaveCount(0)
  await expect(page.locator('path.space[data-space-uid]').first()).toBeAttached()
  await expect(page.locator('.center__toolbar .stale-chip')).toHaveCount(0)
}

async function selectShop(page, code) {
  const card = code ? page.locator('.space-card').filter({ hasText: code }) : page.locator('.space-card').first()
  await expect(card.locator('.space-card__code')).toBeVisible()
  const selectedCode = await card.locator('.space-card__code').innerText()
  await card.click()
  await expect(page.locator('.detail__code')).toHaveText(selectedCode)
  return selectedCode
}

async function openShop(page) {
  await page.getByTitle('编辑铺位', { exact: true }).click()
  await expect(dialog(page)).toContainText('You own editing')
}

async function saveShop(page, name) {
  await field(dialog(page), '铺位名称').fill(name)
  const committed = page.waitForResponse(response => response.request().method() === 'PATCH'
    && /\/api\/spaces\/[^/]+$/.test(new URL(response.url()).pathname))
  await dialog(page).getByRole('button', { name: '保存', exact: true }).click()
  expect((await committed).status()).toBe(200)
  await expect(dialog(page)).toHaveCount(0)
  await expect(page.locator('.detail__name')).toHaveText(name)
}

async function evidence(page, testInfo, name) {
  const path = testInfo.outputPath(name + '.png')
  await page.screenshot({ path, fullPage: true, animations: 'disabled' })
  await testInfo.attach(name, { path, contentType: 'image/png' })
}

async function context(browser, account, options = {}) {
  const result = await browser.newContext({ viewport: { width: 1440, height: 1000 }, ...options })
  const page = await result.newPage()
  try { await login(page, account) } catch (error) { await result.close(); throw error }
  return { context: result, page }
}

test('one shop is exclusive across layers; another shop remains editable; saves converge', async ({ browser }, testInfo) => {
  const a = await context(browser, 'qa01')
  const b = await context(browser, 'qa02')
  try {
    const first = await selectShop(a.page)
    await selectShop(b.page, first)
    await openShop(a.page)
    await expect(b.page.getByTitle('编辑铺位', { exact: true })).toBeDisabled()
    await expect(b.page.locator('.detail__readonly')).toContainText('Qualification 01')
    await b.page.getByRole('tab', { name: 'TC 租户协调' }).click()
    await selectShop(b.page, first)
    await expect(b.page.locator('.tl-actions button[title="编辑"]').first()).toBeDisabled()
    await evidence(b.page, testInfo, 'cross-layer-ownership')
    const second = await b.page.locator('.space-card').nth(1).locator('.space-card__code').innerText()
    await selectShop(b.page, second)
    await openShop(b.page)
    await saveShop(b.page, 'Independent shop saved')
    await selectShop(b.page, first)
    await saveShop(a.page, 'Synchronized shop saved')
    await expect(b.page.locator('.detail__name')).toHaveText('Synchronized shop saved')
    await expect(b.page.getByTitle('编辑铺位', { exact: true })).toBeEnabled()
    await evidence(b.page, testInfo, 'committed-update-converged')
  } finally {
    await a.context.close()
    await b.context.close()
  }
})

test('two tabs with the same account compete and cancel releases ownership', async ({ browser }, testInfo) => {
  const a = await context(browser, 'qa03')
  const tab = await a.context.newPage()
  try {
    // A new tab restores the shared login but creates its own editing identity.
    await tab.goto(baseURL)
    await expect(tab.locator('path.space[data-space-uid]').first()).toBeAttached()
    await expect(tab.locator('.center__toolbar .stale-chip')).toHaveCount(0)
    const code = await selectShop(a.page)
    await selectShop(tab, code)
    await openShop(a.page)
    await expect(tab.getByTitle('编辑铺位', { exact: true })).toBeDisabled()
    await dialog(a.page).getByRole('button', { name: '取消', exact: true }).click()
    await expect(tab.getByTitle('编辑铺位', { exact: true })).toBeEnabled()
    await openShop(tab)
    await evidence(tab, testInfo, 'second-tab-acquired-after-cancel')
    await dialog(tab).getByRole('button', { name: '取消', exact: true }).click()
  } finally { await a.context.close() }
})

test('disconnect preserves draft and requires explicit reconciliation before saving', async ({ browser }, testInfo) => {
  test.setTimeout(120_000)
  const a = await context(browser, 'qa04')
  try {
    await selectShop(a.page)
    await openShop(a.page)
    await field(dialog(a.page), '铺位名称').fill('Preserved disconnected draft')
    await a.context.setOffline(true)
    await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeDisabled({ timeout: 45_000 })
    await expect(field(dialog(a.page), '铺位名称')).toHaveValue('Preserved disconnected draft')
    await evidence(a.page, testInfo, 'offline-draft-disabled')
    await a.context.setOffline(false)
    await expect(a.page.locator('.center__toolbar .stale-chip')).toHaveCount(0, { timeout: 30_000 })
    await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeDisabled()
    await dialog(a.page).getByRole('button', { name: 'Reacquire and compare' }).click()
    await expect(dialog(a.page)).toContainText('Current server values')
    await expect(field(dialog(a.page), '铺位名称')).toHaveValue('Preserved disconnected draft')
    await dialog(a.page).getByRole('button', { name: 'I reviewed the current values; keep my draft' }).click()
    await saveShop(a.page, 'Preserved disconnected draft')
    await evidence(a.page, testInfo, 'reconciled-draft-saved')
  } finally { await a.context.close() }
})

test('a reconnecting viewer refreshes missed commits without losing selection or zoom', async ({ browser }, testInfo) => {
  const a = await context(browser, 'qa05')
  const b = await context(browser, 'qa53')
  try {
    const code = await selectShop(a.page)
    await selectShop(b.page, code)
    const viewport = b.page.locator('.map-svg > g')
    const originalTransform = await viewport.getAttribute('transform')
    await b.page.getByTitle('放大', { exact: true }).click()
    await expect(viewport).not.toHaveAttribute('transform', originalTransform)
    const transform = await viewport.getAttribute('transform')
    await b.context.setOffline(true)
    await openShop(a.page)
    await saveShop(a.page, 'Missed update recovered')
    await b.context.setOffline(false)
    await expect(b.page.locator('.detail__name')).toHaveText('Missed update recovered', { timeout: 45_000 })
    await expect(b.page.locator('.detail__code')).toHaveText(code)
    await expect(viewport).toHaveAttribute('transform', transform)
    await expect(b.page.getByTitle('编辑铺位', { exact: true })).toHaveCount(0)
    await evidence(b.page, testInfo, 'viewer-reconnected')
  } finally {
    await a.context.close()
    await b.context.close()
  }
})

test('business administrators cannot edit master data but can create operational nodes', async ({ browser }, testInfo) => {
  const a = await context(browser, 'qa51')
  try {
    await selectShop(a.page)
    await expect(a.page.getByTitle('编辑铺位', { exact: true })).toHaveCount(0)
    await expect(a.page.getByTitle('编号变更', { exact: true })).toHaveCount(0)
    await a.page.locator('.tl-actions button[title="编辑"]').first().click()
    await expect(dialog(a.page)).toContainText('You own editing')
    await field(dialog(a.page), '备注').fill('Authorized operational note')
    await dialog(a.page).getByRole('button', { name: '保存', exact: true }).click()
    await expect(dialog(a.page)).toHaveCount(0)
    await expect(a.page.locator('.tl-remark').first()).toContainText('Authorized operational note')
    await evidence(a.page, testInfo, 'business-role-operational-edit')
  } finally { await a.context.close() }
})

test('expired ownership is reclaimable and an old draft cannot overwrite a later save', async ({ browser }, testInfo) => {
  test.setTimeout(150_000)
  const a = await context(browser, 'qa06')
  const b = await context(browser, 'qa07')
  try {
    const code = await selectShop(a.page)
    await selectShop(b.page, code)
    await openShop(a.page)
    await field(dialog(a.page), '铺位名称').fill('Old uncommitted draft')
    await expect(b.page.getByTitle('编辑铺位', { exact: true })).toBeDisabled()
    await a.context.setOffline(true)
    await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeDisabled()
    // Exercise the real server expiry; no fake timers or database mutation.
    await expect(b.page.getByTitle('编辑铺位', { exact: true })).toBeEnabled({ timeout: 80_000 })
    await openShop(b.page)
    await saveShop(b.page, 'Saved by the new owner')
    await a.context.setOffline(false)
    await expect(a.page.locator('.center__toolbar .stale-chip')).toHaveCount(0)
    await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeDisabled()
    await dialog(a.page).getByRole('button', { name: 'Reacquire and compare' }).click()
    await expect(dialog(a.page)).toContainText('Saved by the new owner')
    await expect(field(dialog(a.page), '铺位名称')).toHaveValue('Old uncommitted draft')
    await evidence(a.page, testInfo, 'expired-owner-compares-later-save')
    await dialog(a.page).getByRole('button', { name: '取消', exact: true }).click()
    await expect(a.page.locator('.detail__name')).toHaveText('Saved by the new owner')
  } finally {
    await a.context.close()
    await b.context.close()
  }
})

for (const [device, account, viewport] of [
  ['phone', 'qa08', { width: 390, height: 844 }],
  ['tablet', 'qa09', { width: 1100, height: 820 }],
]) {
  test(`${device} viewport can select a shop, edit with ownership and cancel`, async ({ browser }, testInfo) => {
    const a = await context(browser, account, { viewport, isMobile: true, hasTouch: true })
    try {
      if (device === 'phone') await a.page.getByRole('button', { name: '目录面板，当前 peek' }).click()
      else await a.page.getByTitle('展开目录', { exact: true }).click()
      await selectShop(a.page)
      await openShop(a.page)
      await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeEnabled()
      await evidence(a.page, testInfo, `${device}-ownership-editor`)
      await dialog(a.page).getByRole('button', { name: '取消', exact: true }).click()
      await expect(dialog(a.page)).toHaveCount(0)
      expect(await a.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    } finally { await a.context.close() }
  })
}

async function coldContext(browser, account, viewport, touch) {
  const result = await browser.newContext({ viewport, isMobile: touch, hasTouch: touch, serviceWorkers: 'block' })
  const page = await result.newPage()
  const cdp = await result.newCDPSession(page)
  await cdp.send('Network.enable')
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true })
  try {
    await login(page, account)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('path.space[data-space-uid]').first()).toBeAttached()
    await expect(page.locator('.center__toolbar .stale-chip')).toHaveCount(0)
  } catch (error) {
    await result.close()
    throw error
  }
  return { context: result, page, cdp }
}

async function showShops(page, device) {
  if (device === 'phone') await page.getByRole('button', { name: '目录面板，当前 peek' }).click()
  if (device === 'tablet') await page.getByTitle('展开目录', { exact: true }).click()
}

for (const [device, owner, other, viewport, touch] of [
  ['desktop', 'qa10', 'qa11', { width: 1440, height: 1000 }, false],
  ['phone', 'qa12', 'qa13', { width: 390, height: 844 }, true],
  ['tablet', 'qa14', 'qa15', { width: 1100, height: 820 }, true],
]) {
  test(`${device} cold start, suspend, disconnect, reconnect and collision`, async ({ browser }, testInfo) => {
    test.setTimeout(240_000)
    const a = await coldContext(browser, owner, viewport, touch)
    const b = await coldContext(browser, other, viewport, touch)
    let writes = 0
    a.page.on('request', request => {
      if (request.method() === 'PATCH') writes += 1
    })
    try {
      expect(await a.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
      await showShops(a.page, device)
      const code = await selectShop(a.page)
      await openShop(a.page)
      const draft = `Draft survives ${device}`
      await field(dialog(a.page), '铺位名称').fill(draft)
      await showShops(b.page, device)
      await selectShop(b.page, code)
      await expect(b.page.getByTitle('编辑铺位', { exact: true })).toBeDisabled()
      await evidence(b.page, testInfo, `${device}-collision-readonly`)
      // Headless Chromium does not emit the page lifecycle freeze event for CDP state changes.
      await a.page.evaluate(() => window.dispatchEvent(new Event('freeze')))
      await expect(field(dialog(a.page), '铺位名称')).toHaveValue(draft)
      await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeDisabled()
      await expect(b.page.getByTitle('编辑铺位', { exact: true })).toBeDisabled()
      await a.page.evaluate(() => window.dispatchEvent(new Event('resume')))
      await expect(a.page.locator('.center__toolbar .stale-chip')).toHaveCount(0, { timeout: 30_000 })
      await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeDisabled()
      await a.context.setOffline(true)
      await expect(field(dialog(a.page), '铺位名称')).toHaveValue(draft)
      await a.context.setOffline(false)
      await expect(a.page.locator('.center__toolbar .stale-chip')).toHaveCount(0, { timeout: 30_000 })
      await expect(dialog(a.page).getByRole('button', { name: '保存', exact: true })).toBeDisabled()
      await expect(field(dialog(a.page), '铺位名称')).toHaveValue(draft)
      expect(writes).toBe(0)
      // Frozen pages stop renewal. Expiry must release the shop without a cancel.
      await expect(b.page.getByTitle('编辑铺位', { exact: true })).toBeEnabled({ timeout: 80_000 })
      await openShop(b.page)
      const saved = `Saved after ${device} suspension`
      await saveShop(b.page, saved)
      await dialog(a.page).getByRole('button', { name: 'Reacquire and compare' }).click()
      await expect(dialog(a.page)).toContainText(saved)
      await expect(field(dialog(a.page), '铺位名称')).toHaveValue(draft)
      expect(writes).toBe(0)
      await dialog(a.page).getByRole('button', { name: '取消', exact: true }).click()
      await expect(a.page.locator('.detail__name')).toHaveText(saved)
      await expect(a.page.locator('.detail__code')).toHaveText(code)
    } finally {
      await a.context.close()
      await b.context.close()
    }
  })
}
