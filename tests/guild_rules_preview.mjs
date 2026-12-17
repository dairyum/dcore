// Build in memory and intercept every browser request, including external assets.
import { chromium } from 'playwright'
import { build } from '../dashboard/node_modules/vite/dist/node/index.js'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const { output } = await build({ root: resolve('dashboard'), build: { write: false } })
const files = new Map(output.map(file => ['/' + file.fileName, file.code ?? file.source]))
const browser = await chromium.launch({ headless: true, channel: process.env.DCORE_BROWSER })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(5000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  let admin = true
  const original = '123456789012345678'
  const extra = '123456789012345679'
  let config = { revision: 0, whitelisted: [original], blacklisted: [], minimum_members: 100, bye_message: 'Goodbye' }
  await page.route('**/*', route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.hostname !== 'localhost') return route.abort()
    const path = url.pathname
    if (path === '/api/me') return route.fulfill({ json: { authenticated: true, is_admin: admin, user: { id: original, username: 'Local' } } })
    if (path === '/api/admin/guild_config') {
      if (request.method() === 'GET') return route.fulfill({ json: config })
      config = { ...request.postDataJSON(), revision: 1 }
      return route.fulfill({ json: { config } })
    }
    if (path.startsWith('/api/')) return route.fulfill({ json: {} })
    const body = files.get(path === '/admin' ? '/index.html' : path)
    if (!body) return route.abort()
    return route.fulfill({ body, contentType: path.endsWith('.js') ? 'application/javascript' :
      path.endsWith('.css') ? 'text/css' : 'text/html' })
  })
  await page.goto('http://localhost/admin')
  await page.getByRole('button', { name: 'Server access' }).click()
  const rules = page.locator('.guild-rules')
  await rules.getByText(original).waitFor()
  await rules.getByLabel('Discord server ID').fill(extra)
  await rules.locator('select').selectOption('blacklisted')
  await rules.getByText('Add rule').click()
  await rules.getByText('Save changes').click()
  await rules.getByText(/New joins/).waitFor()
  assert.deepEqual(config.whitelisted, [original])
  assert.deepEqual(config.blacklisted, [extra])
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 920 })
    assert.ok(await rules.evaluate(el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= innerWidth + 1))
    if (process.env.DCORE_PREVIEW) await rules.screenshot({ path: '.dcore-live/rules-' + width + '.png' })
  }
  await rules.getByLabel('Filter server IDs').fill(extra)
  assert.equal(await rules.getByText(original).count(), 0)
  await rules.getByLabel('Remove ' + extra).click()
  await rules.getByText('Discard').click()
  await rules.getByText(extra).waitFor()
  admin = false
  await page.reload()
  await page.getByText('PERMISOS INSUFICIENTES').waitFor()
  assert.deepEqual(errors, [])
  console.log('Guild rules UI passed')
} finally {
  await browser.close()
}
