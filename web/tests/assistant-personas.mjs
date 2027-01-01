// 在隔离页面验证真实组件；可用 BROWSER_MODULE 指定兼容 Playwright 的本地启动模块。
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const root = fileURLToPath(new URL('../', import.meta.url))
const { launch } = process.env.BROWSER_MODULE ? await import(process.env.BROWSER_MODULE) : (await import('playwright')).chromium
const result = await build({
  stdin: { resolveDir: root, loader: 'jsx', contents: `
    import {createRoot} from 'react-dom/client'
    import {PetPicker} from './src/components/assistant/pet/PetPicker'
    import {useAppearance} from './src/components/assistant/pet/useAppearance'
    import {BrowserRouter} from 'react-router-dom'
    import AIPage from './src/pages/ai'
    import i18n from 'i18next'
    import {initReactI18next} from 'react-i18next'
    i18n.use(initReactI18next).init({lng:'zh',resources:{zh:{translation:{}}},initImmediate:false})
    function App(){
      const a=useAppearance(true)
      if (location.search) return <><output>{a.catalog?.selection}</output><BrowserRouter><AIPage/></BrowserRouter></>
      return <><output>{a.catalog?.persona?.name || 'builtin'}:{a.pet?.key || 'builtin'}</output><PetPicker appearance={a}/></>
    }
    createRoot(document.querySelector('#root')).render(<App/>)` },
  alias: { '@': root+'src' }, jsx: 'automatic', bundle: true, write: false, outdir: 'memory',
  loader: { '.webp': 'dataurl', '.png': 'dataurl', '.svg': 'dataurl', '.css': 'empty' }, define: { 'process.env.NODE_ENV': '"production"' },
})
const browser = await launch({ headless: true })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(5000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  const key = 'a'.repeat(24)
  let book = { items: [], selected: 'misaka_20001', revision: '' }
  let writes = 0
  let selection = 'builtin'
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url())
    if (url.hostname !== 'test.invalid') return route.abort()
    if (['/', '/ai'].includes(url.pathname)) return route.fulfill({ contentType: 'text/html', body: '<div id="root"></div>' })
    if (url.pathname.endsWith('/providers')) return route.fulfill({ json: [] })
    if (url.pathname.includes('/config/')) return route.fulfill({ json: { value: 'false' } })
    if (url.pathname.endsWith('/pets/selection')) {
      selection = req.postDataJSON().key
      return route.fulfill({ status: 204 })
    }
    if (url.pathname.endsWith('/personas')) {
      if (req.method() === 'PUT') {
        book = req.postDataJSON()
        book.revision = 'b'.repeat(24)
        writes++
      }
      return route.fulfill({ json: book })
    }
    if (url.pathname.endsWith('/pets')) return route.fulfill({ json: {
      selection, default: 'builtin', items: [{ name: '画像甲', key }], versions: { [key]: 1 }, persona: book.items.find(i => i.key === book.selected),
    } })
    if (url.pathname.endsWith(key)) return route.fulfill({ json: { key, images: { idle: await page.evaluate(() => document.createElement('canvas').toDataURL('image/webp')) } } })
    return route.abort()
  })
  await page.goto('https://test.invalid')
  await page.addScriptTag({ content: result.outputFiles.find(f => f.path.endsWith('.js')).text })
  const click = k => page.getByText('assistant.appearance.'+k, { exact: true }).last().click()
  await page.locator('.pet-picker-trigger').click()
  await click('personas')
  await click('newPersona')
  await page.locator('input[placeholder]').fill('风格甲')
  await page.locator('textarea').fill('简明')
  await page.locator('.ant-select').click()
  await page.getByText('画像甲', { exact: true }).last().click()
  await click('save')
  await click('use')
  await page.locator('output').filter({ hasText: '风格甲:'+key }).waitFor()
  assert.equal(book.items[0].pet, key)
  await click('remove')
  await page.locator('.ant-popconfirm-buttons .ant-btn-primary').click()
  await page.locator('output').filter({ hasText: 'builtin:builtin' }).waitFor()
  assert.equal(book.items.length, 0)
  assert.equal(writes, 3)
  assert.deepEqual(errors, [])
  console.log('PASS 人设新增、绑定、切换、删除及恢复个人选择')
  // 助手关闭时也应能从 AI 分页进入，选择后通知同页的悬浮实例。
  selection = 'default'
  await page.goto('https://test.invalid/ai?key=assistant')
  await page.addScriptTag({ content: result.outputFiles.find(f => f.path.endsWith('.js')).text })
  await page.locator('.ant-alert-action button').filter({ hasText: 'assistant.appearance.title' }).click()
  await page.locator('section .pet-choice canvas').waitFor()
  const builtin = page.locator('section .pet-choice').filter({ hasText: 'assistant.appearance.builtin' })
  assert.equal(await builtin.count(), 1)
  assert.equal(await builtin.locator('canvas').getAttribute('width'), '192')
  await builtin.getByText('assistant.appearance.selected', { exact: true }).waitFor()
  const follow = page.getByRole('switch', { name: 'assistant.appearance.follow' })
  await follow.click()
  await page.locator('output').filter({ hasText: 'builtin' }).waitFor()
  await follow.click()
  await page.locator('output').filter({ hasText: 'default' }).waitFor()
  assert.equal(new URL(page.url()).searchParams.get('key'), 'appearance')
  await page.locator('section .pet-choice').filter({ hasText: '画像甲' }).locator('button').first().click()
  await page.locator('output').filter({ hasText: key }).waitFor()
  assert.deepEqual(errors, [])
  console.log('PASS AI 分页入口、内嵌形象列表、选择同步')
} finally { await browser.close() }
