import assert from 'node:assert/strict'
import { codexAction, codexGroups, lookFrame, playCodex } from '../src/components/assistant/pet/renderers/codex.js'

assert.equal(codexGroups.length, 9)
assert.equal(codexAction('thinking'), 'waiting')
assert.equal(codexAction('happy', { happy: 'idle' }), 'idle')
assert.equal(codexAction('sad', { sad: 'oops' }), 'failed')
assert.equal(codexAction('tap'), 'waving')
assert.equal(codexAction('unknown'), 'idle')
for (let i = 0; i < 16; i++) {
  const radians = i * Math.PI / 8
  assert.equal(lookFrame(Math.sin(radians), -Math.cos(radians)), 72 + i)
}

// 离线模拟画布和时钟，验证有效列数、一次性动作、视线覆盖和停止行为。
const tasks = new Map()
const frames = []
const canvas = {
  getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }),
  getContext: () => ({ clearRect() {}, drawImage: (_, x, y) => frames.push(y / 208 * 8 + x / 192) }),
}
const tick = (delay) => {
  const task = [...tasks.keys()].find(fn => tasks.get(fn) === delay)
  assert.ok(task)
  tasks.delete(task)
  task()
}
globalThis.window = new EventTarget()
globalThis.setTimeout = (fn, delay) => { tasks.set(fn, delay); return fn }
globalThis.clearTimeout = fn => tasks.delete(fn)
const move = () => window.dispatchEvent(Object.assign(new Event('pointermove'), { clientX: 100, clientY: 50 }))
const wave = playCodex(canvas, {}, { action: 'waving', state: 'tap' })
for (let i = 0; i < 4; i++) tick(160)
assert.deepEqual(frames, [24, 25, 26, 27, 0])
wave()
for (const gaze of [false, true]) {
  const stop = playCodex(canvas, {}, { action: 'idle', state: 'idle', gaze, randomIdle: true })
  move()
  assert.equal(frames.at(-1), gaze ? 76 : 0)
  if (gaze) tick(1100)
  for (let i = 0; i < 6; i++) tick(360)
  assert.equal(frames.at(-1), 0)
  tick([...tasks.values()].find(delay => delay >= 12000))
  assert.ok([24, 32].includes(frames.at(-1)))
  stop()
  move()
  assert.equal(tasks.size, 0)
}
playCodex(canvas, {}, { action: 'idle', state: 'idle', gaze: true, randomIdle: true, reduced: true })
move()
assert.equal(frames.at(-1), 0)
assert.equal(tasks.size, 0)
console.log('Codex V1/V2 帧序、动作、视线、随机待机、减少动态和清理通过')
