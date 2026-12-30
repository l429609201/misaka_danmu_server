// 使用真实事件流解析库和模拟浏览器；禁止向服务器发送请求。
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { openEventStream, subscribeSSE } from '../src/apis/sse.js'

const tick = () => new Promise(resolve => setImmediate(resolve))

test('持续订阅退避、换令牌、白名单与一次性操作禁止重放', async t => {
  const previous = globalThis.fetch
  globalThis.window = globalThis
  globalThis.document = Object.assign(new EventTarget(), { cookie: 'danmu_token=first', hidden: false })
  t.after(() => {
    globalThis.fetch = previous
    delete globalThis.window
    delete globalThis.document
  })
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'] })
  const requests = []
  const errors = []
  const events = []
  globalThis.fetch = async (_, { headers }) => {
    requests.push(headers.get('Authorization'))
    if (requests.length === 1) return new Response(null, { status: 401 })
    if (requests.length === 2) return new Response(': heartbeat\n\ndata: ok\n\n', {
      headers: { 'Content-Type': 'text/event-stream; charset=utf-8' },
    })
    return new Response('<html/>', { headers: { 'Content-Type': 'text/html' } })
  }
  const stop = subscribeSSE('/mock', {
    onmessage: event => events.push(event.data), onerror: error => errors.push(error.status),
  })
  await tick()
  assert.deepEqual(errors, [401])
  document.cookie = 'danmu_token=second'
  t.mock.timers.tick(29999)
  assert.equal(requests.length, 1)
  t.mock.timers.tick(1)
  await tick()
  assert.deepEqual(events, ['ok'])
  document.hidden = true
  document.dispatchEvent(new Event('visibilitychange'))
  t.mock.timers.tick(5000)
  assert.equal(requests.length, 2)
  document.cookie = ''
  document.hidden = false
  document.dispatchEvent(new Event('visibilitychange'))
  await tick()
  assert.deepEqual(requests, ['Bearer first', 'Bearer second', null])
  assert.equal(errors.at(-1), 200)
  stop()
  await assert.rejects(openEventStream('/mock-update', {}), /事件流/)
  document.dispatchEvent(new Event('visibilitychange'))
  t.mock.timers.tick(90000)
  await tick()
  assert.equal(requests.length, 4)
})
