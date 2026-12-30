// 使用离线文档与真实 Swagger 资源；浏览器请求全部拦截。
import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'
const { chromium } = await import(process.env.PLAYWRIGHT_CORE || 'playwright-core')

const [html, specification] = JSON.parse(execFileSync('venv/bin/python', ['-B', '-c', `
import asyncio, json
from fastapi import FastAPI
from src.api.control import control_router
from src.api.control.openapi_docs import build_control_api_openapi, register_control_api_docs
app = FastAPI()
app.include_router(control_router, prefix='/api/control', tags=['External Control API'])
register_control_api_docs(app)
page = asyncio.run(app.routes[-1].endpoint())
print(json.dumps([page.body.decode(), build_control_api_openapi(app)]))
`]))
// 逐条验证所有动作引用，覆盖 Swagger 未展开时延迟解析的嵌套类型。
let references = 0
function checkPointers(value) {
  if (!value || typeof value !== 'object') return
  if (value.$ref) {
    assert.ok(value.$ref.startsWith('#/'))
    let target = specification
    for (const part of value.$ref.slice(2).split('/')) {
      target = target[part.replaceAll('~1', '/').replaceAll('~0', '~')]
      assert.ok(target, value.$ref)
    }
    references++
  }
  Object.values(value).forEach(checkPointers)
}
for (const { post } of Object.values(specification.paths)) checkPointers(post['x-action-schemas'])
console.log(`已验证 ${references} 条动作引用`)
const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(5000)
  const errors = []
  page.on('pageerror', e => errors.push(e))
  const sent = []
  await page.route('**/*', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.startsWith('/static/swagger-ui/')) return route.fulfill({ path: '.' + path })
    if (path === '/api/control/docs') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: html })
    if (path === '/api/control/openapi.json') return route.fulfill({ json: specification })
    if (request.method() === 'POST') {
      sent.push(request.postDataJSON())
      return route.fulfill({ json: { code: 200, data: [], missing: [] } })
    }
    return route.abort()
  })
  await page.goto('https://mock.invalid/api/control/docs#/External%20Control%20API/danmaku_operation')
  // Swagger 将引用错误渲染为页面内容，不一定抛出 JS 异常。
  const checkReferences = async () => {
    const messages = await page.getByText(/Could not resolve reference:/).allTextContents()
    assert.equal(messages.length, 0, messages.join('\n'))
    assert.equal(await page.locator('.errors-wrapper:visible').count(), 0)
  }
  await page.locator('[data-path="/api/control/danmaku"]').first().waitFor()
  async function expand(domain) {
    const block = page.locator('.opblock').filter({ has: page.locator(`.opblock-summary-path[data-path="/api/control/${domain}"]`) })
    if (!await block.evaluate(el => el.classList.contains('is-open'))) await block.locator('.opblock-summary').click()
    await block.locator('.control-form').waitFor()
    return block
  }
  const catalog = await expand('catalog')
  const field = (block, name) => block.locator(`.control-form [name="${name}"]`).first()
  const body = async block => JSON.parse(await block.locator('textarea.body-param__text').inputValue())
  const select = async (block, action) => {
    await block.locator('.examples-select-element').first().selectOption(action)
    await block.locator('.control-form strong').filter({ hasText: '.' + action.replace('autoImportTmdb', 'autoImport') }).waitFor()
  }
  await field(catalog, 'limit').fill('12')
  await field(catalog, 'keyword').fill('测试')
  await Promise.all([page.waitForResponse(r => r.url().endsWith('/catalog')), catalog.locator('button.execute').click()])
  assert.deepEqual(sent[0], { action: 'list', arguments: { limit: 12, keyword: '测试' } })
  await select(catalog, 'describe')
  await field(catalog, 'domain').selectOption('task')
  assert.deepEqual((await body(catalog)).arguments, { domain: 'task' })
  await field(catalog, 'action').selectOption('detail')
  assert.deepEqual((await body(catalog)).arguments, { domain: 'task', action: 'detail' })
  const dm = await expand('danmaku')
  await checkReferences()
  await select(dm, 'autoImport')
  await field(dm, 'season').fill('')
  assert.equal(await field(dm, 'season').evaluate(e => e.required), true)
  await field(dm, 'episode').fill('')
  await field(dm, 'searchType').selectOption('tmdb')
  await field(dm, 'searchTerm').fill('27205')
  await field(dm, 'mediaType').selectOption('movie')
  assert.deepEqual((await body(dm)).arguments, { searchType: 'tmdb', searchTerm: '27205', mediaType: 'movie' })
  await select(dm, 'editedImport')
  await field(dm, 'episodeIndex').fill('3')
  assert.equal((await body(dm)).arguments.episodes[0].episodeIndex, 3)
  for (const [path, { post }] of Object.entries(specification.paths)) {
    const domain = path.split('/').pop()
    const block = { catalog, danmaku: dm }[domain] || await expand(domain)
    for (const [action, schema] of Object.entries(post['x-action-schemas'])) {
      await select(block, action)
      assert.equal((await body(block)).action, action)
      for (const name of Object.keys(schema.properties)) assert.ok(await field(block, name).count() || schema.properties[name].type === 'array', `${domain}.${action}.${name}`)
      assert.equal(await block.locator('.control-form :invalid').count(), 0, `${domain}.${action}`)
    }
  }
  assert.equal(sent.length, 1)
  assert.deepEqual(errors, [])
  await checkReferences()
  console.log('动作切换、级联选择、提交、条件必填和分集编辑通过')
} finally { await browser.close() }
