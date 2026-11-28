/* Optional real-browser smoke test. Requires Playwright + Edge/Chromium.
 * Starts isolated mock BE/FE servers, never uses the active app or paid LLMs.
 * BACKEND_PYTHON points to a Python environment with backend requirements.
 * PLAYWRIGHT_MODULE_PATH optionally points to an existing Playwright install.
 */
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { spawn } = require('node:child_process')
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright')

const root = path.resolve(__dirname, '../..')
const backend = path.join(root, 'backend')
const frontend = path.join(root, 'frontend')
const backendUrl = 'http://127.0.0.1:18000'
const frontendUrl = 'http://127.0.0.1:15173'
fs.mkdirSync(path.join(root, 'tmp'), { recursive: true })
const dataDir = fs.mkdtempSync(path.join(root, 'tmp', 'experiment-e2e-'))
const servers = []
let browser

function start(executable, args, cwd, env) {
  const child = spawn(executable, args, { cwd, env: { ...process.env, ...env }, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  child.testLog = ''
  child.testError = null
  for (const stream of [child.stdout, child.stderr]) stream.on('data', chunk => { child.testLog = (child.testLog + chunk).slice(-4000) })
  child.on('error', error => { child.testError = error })
  servers.push(child)
  return child
}
async function waitFor(url, process) {
  for (let i = 0; i < 100; i++) {
    if (process.testError) throw process.testError
    if (process.exitCode !== null) throw new Error(`Test server exited: ${process.testLog}`)
    try { if ((await fetch(url)).ok) return } catch { /* Wait for startup. */ }
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  throw new Error(`Test server did not become ready: ${process.testLog}`)
}
async function main() {
  for (const url of [backendUrl, frontendUrl]) {
    let inUse = false
    try { await fetch(url); inUse = true } catch { /* Available. */ }
    assert.equal(inUse, false, `Refusing to use an occupied test port: ${url}`)
  }
  const py = process.env.BACKEND_PYTHON || path.join(backend, '.venv', 'Scripts', 'python.exe')
  const be = start(py, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '18000'], backend, {
    DATA_DIR: dataDir, GENERATION_PROVIDER: 'mock', CORS_ALLOWED_ORIGINS: frontendUrl,
    PYTHONPATH: [path.join(backend, '.test_dependencies'), process.env.PYTHONPATH].filter(Boolean).join(path.delimiter),
  })
  const fe = start(process.execPath, [path.join(frontend, 'node_modules/vite/bin/vite.js'), '--host', '127.0.0.1', '--port', '15173', '--strictPort'], frontend, { VITE_API_BASE_URL: backendUrl })
  await Promise.all([waitFor(`${backendUrl}/health`, be), waitFor(frontendUrl, fe)])
  browser = await chromium.launch({ headless: true, ...(process.platform === 'win32' ? { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' } : {}) })
  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } })
  const pageErrors = []
  const generationRequests = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('request', request => {
    if (request.url().endsWith('/api/summaries/generate')) generationRequests.push(request.postDataJSON())
  })
  await page.goto(frontendUrl)
  const uploaded = page.waitForResponse(response => response.url().endsWith('/api/datasets/upload') && response.status() === 200)
  await page.locator('input[type=file]').setInputFiles({ name: 'retail-e2e.csv', mimeType: 'text/csv', buffer: Buffer.from(
    'Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n1,A,Alpha,10,2011-01-10,2,1,UK\n2,A,Alpha,20,2011-02-10,2,1,UK\n3,B,Beta,30,2011-03-10,2,,UK\n4,B,Beta,10,2011-03-11,2,2,France\n') })
  await uploaded
  await page.locator('.sidebar__item').filter({ hasText: 'Experiment Setup' }).click()
  await page.getByLabel('Scenario', { exact: true }).selectOption('S03')
  await page.getByRole('button', { name: 'Prepare Experiment', exact: true }).click()
  await page.getByRole('heading', { name: '3. Baseline Results', exact: true }).waitFor()
  const saved = await page.evaluate(() => JSON.parse(sessionStorage.getItem('retail-experiment-v2')))
  assert.ok(saved.snapshotId && saved.datasetId)
  const snapshot = await (await fetch(`${backendUrl}/api/snapshots/${saved.snapshotId}`)).json()
  assert.equal(snapshot.queryable_views.length, 0)
  assert.equal(generationRequests.length, 0)
  assert.equal(await page.getByRole('button', { name: /All Baselines/ }).count(), 0)
  const card = method => page.locator('section.ai-summary__card').filter({ has: page.getByRole('heading', { name: new RegExp(`^${method} —`) }) })
  const runIdOf = method => card(method).locator('dd').filter({ hasText: /^run_/ }).innerText()
  for (const method of ['B1', 'B2', 'B3']) {
    const countBefore = generationRequests.length
    await card(method).getByRole('button', { name: `Generate ${method}`, exact: true }).click()
    await card(method).getByRole('button', { name: `Regenerate ${method}`, exact: true }).waitFor()
    assert.deepEqual(generationRequests.slice(countBefore).map(r => r.method), [method], 'Individual button must call only its own BE method')
  }
  assert.equal(await page.getByRole('status').filter({ hasText: /^completed$/ }).count(), 3)
  assert.deepEqual(generationRequests.map(r => r.method), ['B1', 'B2', 'B3'])
  assert.ok(generationRequests.every(r => r.snapshot_id === saved.snapshotId && !('expected_facts' in r)))
  assert.match(await card('B2').innerText(), /Candidate facts\s+9/)
  assert.match(await card('B2').innerText(), /Selected facts\s+8/)
  assert.match(await card('B3').innerText(), /Operation count \(excluding finish\)\s+1/)
  const keptB1 = await runIdOf('B1')
  const keptB3 = await runIdOf('B3')
  const oldB2 = await runIdOf('B2')
  await card('B2').getByRole('button', { name: 'Regenerate B2', exact: true }).click()
  await card('B2').getByRole('button', { name: 'Regenerate B2', exact: true }).waitFor()
  assert.equal(await runIdOf('B1'), keptB1)
  assert.equal(await runIdOf('B3'), keptB3)
  assert.notEqual(await runIdOf('B2'), oldB2)
  assert.deepEqual(generationRequests.slice(3).map(r => r.method), ['B2'])
  await card('B2').getByRole('button', { name: 'View Selected Facts' }).click()
  assert.equal(await card('B2').locator('.ai-summary__fact-list li').count(), 8)
  await card('B3').getByRole('button', { name: 'View Operation Trace' }).click()
  assert.match(await card('B3').innerText(), /aggregate_kpi/)
  assert.match(await card('B3').innerText(), /finish/)
  await card('B1').getByRole('button', { name: 'View Input' }).click()
  assert.equal(await card('B1').locator('tbody tr').count(), 3)
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'Expanded facts/tables must not overflow the page')
  await page.screenshot({ path: path.join(dataDir, 'baseline-results.png'), fullPage: true })
  const countBeforeRefresh = generationRequests.length
  await page.reload()
  await card('B1').getByRole('button', { name: 'Generate B1', exact: true }).waitFor()
  assert.match(await page.locator('.ai-summary__context').innerText(), new RegExp(saved.snapshotId))
  assert.equal(generationRequests.length, countBeforeRefresh, 'Refresh must not silently regenerate outputs')
  // A single failed method remains visible and must not stop the other methods.
  await page.route('**/api/summaries/generate', async route => {
    if (route.request().postDataJSON().method === 'B2') await route.fulfill({ status: 429, contentType: 'application/json', body: JSON.stringify({ detail: { code: 'LLM_RATE_LIMITED' } }) })
    else await route.continue()
  })
  for (const method of ['B1', 'B2', 'B3']) {
    await card(method).getByRole('button', { name: `Generate ${method}`, exact: true }).click()
    await card(method).getByRole('button', { name: method === 'B2' ? 'Retry B2' : `Regenerate ${method}`, exact: true }).waitFor()
  }
  assert.match(await card('B2').innerText(), /Provider rate limit reached/)
  assert.match(await card('B3').innerText(), /completed/)
  const b1AfterAll = await runIdOf('B1')
  const b3AfterAll = await runIdOf('B3')
  const beforeRetry = generationRequests.length
  await page.unroute('**/api/summaries/generate')
  let releaseRetry
  const heldRetry = new Promise(resolve => { releaseRetry = resolve })
  let signalStarted
  const retryStarted = new Promise(resolve => { signalStarted = resolve })
  await page.route('**/api/summaries/generate', async route => {
    signalStarted()
    await heldRetry
    await route.continue()
  })
  await card('B2').getByRole('button', { name: 'Retry B2', exact: true }).click()
  await retryStarted
  assert.equal(await card('B2').getByRole('button', { name: 'Generating B2…', exact: true }).isDisabled(), true)
  assert.equal(await card('B1').getByRole('button', { name: 'Regenerate B1', exact: true }).isDisabled(), true)
  assert.equal(await card('B3').getByRole('button', { name: 'Regenerate B3', exact: true }).isDisabled(), true)
  releaseRetry()
  await card('B2').getByRole('button', { name: 'Regenerate B2', exact: true }).waitFor()
  assert.equal(await runIdOf('B1'), b1AfterAll)
  assert.equal(await runIdOf('B3'), b3AfterAll)
  assert.deepEqual(generationRequests.slice(beforeRetry).map(r => r.method), ['B2'])
  await page.unroute('**/api/summaries/generate')
  await page.locator('.sidebar__item').filter({ hasText: 'Experiment Setup' }).click()
  await page.getByLabel('Scenario', { exact: true }).selectOption('S05')
  assert.equal(await page.getByRole('button', { name: 'Prepare Experiment', exact: true }).isDisabled(), true)
  await page.locator('.sidebar__item').filter({ hasText: 'Baseline Results' }).click()
  await page.getByRole('button', { name: 'Go to Experiment Setup', exact: true }).waitFor()
  assert.equal(await page.locator('.ai-summary__fact-list li').count(), 0)
  assert.deepEqual(pageErrors, [])
  console.log(JSON.stringify({ status: 'passed', snapshotId: saved.snapshotId, checks: ['upload', 'catalogue', 'prepare-only-freeze', 'individual-B1-B2-B3-API-buttons', 'single-method-regeneration-preserves-other-runs', 'fact-counts', 'tool-trace', 'refresh', 'method-failure-isolation', 'rate-limit-retry-only-B2', 'disable-overlapping-requests', 'scenario-invalidation', 'pending-scope'], screenshot: path.join(dataDir, 'baseline-results.png') }, null, 2))
}

main().catch(error => { console.error(error); process.exitCode = 1 }).finally(async () => {
  if (browser) await browser.close()
  for (const server of servers) if (server.exitCode === null) server.kill()
})
