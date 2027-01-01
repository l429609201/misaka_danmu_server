import assert from 'node:assert/strict'
import test from 'node:test'
import { isMarketSheet, marketFile, petMarkets, searchMarket } from './petMarketClient.js'

test('三家市场只访问同源目录，不把外部资源链接交给认证客户端', async () => {
  const { signal } = new AbortController()
  for (const { value, home } of petMarkets) {
    const sourceUrl = `${home}${value === 'codex-pets' ? '#/' : ''}pets/sample`
    const api = { get(path, params, options) {
      assert.equal(path, '/api/ui/assistant/pet-market/items')
      assert.deepEqual(params, { market: value, keyword: 'sample', page: 2, pageSize: 8 })
      assert.equal(options.signal, signal)
      return { data: { items: [
        { id: 'one', name: 'Sample', sourceUrl, preview: true },
        { id: 'two', name: 'Other', sourceUrl: `${sourceUrl}/../other`, preview: 'https://example.org' },
      ], hasMore: true } }
    } }
    const { items, hasMore } = await searchMarket(api, value, ' sample ', 2, signal)
    assert.equal(items[0].source, sourceUrl)
    assert.equal(items[0].preview, true)
    assert.equal(items[1].source, home)
    assert.equal(items[1].preview, false)
    assert.equal(hasMore, true)
  }
})

test('拒绝任意来源、越界标识和格式异常的目录', async () => {
  let calls = 0
  const api = { get() { calls++; return { data: { items: [{}], hasMore: false } } } }
  await assert.rejects(searchMarket(api, 'https://example.org', '', 1), /market/)
  await assert.rejects(marketFile(api, 'openpets', '../secret', true), /id/)
  assert.equal(calls, 0)
  await assert.rejects(searchMarket(api, 'petdex', '', 1), /item/)
})

test('只接受预期的图片或 ZIP，拒绝 HTML、SVG、空包和超限文件', async () => {
  function read(type, preview, size = 1) {
    return marketFile({ get(path, params, options) {
      assert.equal(path, `/api/ui/assistant/pet-market/${preview ? 'preview' : 'download'}`)
      assert.deepEqual(params, { market: 'petdex', id: 'sample' })
      assert.equal(options.responseType, 'blob')
      return { data: new Blob([new Uint8Array(size)], { type }) }
    } }, 'petdex', 'sample', preview)
  }
  assert.equal((await read('application/zip', false)).name, 'sample.zip')
  assert.equal((await read('image/webp', true)).name, 'sample.webp')
  assert.equal((await read('image/png', false)).name, 'sample.spritesheet.png')
  await assert.rejects(read('application/zip', true), /format/)
  await assert.rejects(read('image/svg+xml', true), /format/)
  await assert.rejects(read('text/html', false), /format/)
  await assert.rejects(read('image/png', false, 0), /size/)
  await assert.rejects(read('application/zip', false, 8 * 1024 * 1024 + 1), /size/)
})

test('预览识别两版图集和等比缩放图，不裁切普通海报', () => {
  assert.equal(isMarketSheet(1536, 1872), true)
  assert.equal(isMarketSheet(768, 1144), true)
  assert.equal(isMarketSheet(512, 512), false)
  assert.equal(isMarketSheet(0, 0), false)
})
