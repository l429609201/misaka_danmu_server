import assert from 'node:assert/strict'
import { resolveObjectURL } from 'node:buffer'
import { motionGroup, readModel } from '../src/components/assistant/pet/liveModel.js'

// 只使用虚拟清单，不请求实际模型、运行库或生产接口。
globalThis.location = { origin: 'https://mock.invalid' }
const groups = ['Idle', 'Wave', 'TapBody', 'Thinking']
assert.equal(motionGroup(groups, {}, 'idle'), 'Idle')
assert.equal(motionGroup(groups, {}, 'tap'), 'TapBody')
assert.equal(motionGroup(groups, { drag: 'Wave' }, 'drag'), 'Wave')
assert.equal(motionGroup(groups, {}, 'tool'), 'Thinking')
assert.equal(motionGroup(groups, {}, 'unknown'), undefined)
const refs = { Moc: 'test.moc3', Textures: ['tex/a.png'], Motions: { Wave: [{ File: 'wave.motion3.json', Sound: 'voice.wav' }] } }
globalThis.fetch = async url => {
  assert.equal(url.href, 'https://mock.invalid/static/live2d/test/a.model3.json')
  return { ok: true, json: async () => ({ FileReferences: structuredClone(refs) }) }
}
const load = () => readModel('test/a.model3.json')
assert.equal((await load()).FileReferences.Motions.Wave[0].Sound, undefined)
for (const path of ['../test.model3.json', 'https://example.org/a.model3.json', 'a.js']) await assert.rejects(readModel(path), /path/)
for (const file of ['../../secret', '/api/test', 'https://example.org/b.png', '%2e%2e/a.png']) {
  refs.Textures = [file]
  await assert.rejects(load(), /resource/)
}
// 使用真实 Blob URL 验证认证文件的目录拼接、去重与销毁，不连接外部网络。
const path = '角色 (1)/a.model3.json'
const controller = new AbortController()
const requests = []
refs.Textures = ['./tex/a.png', 'tex/a.png']
refs.Physics = 'physics.json'
refs.Expressions = [{ File: 'wave.exp3.json' }]
const asset = async name => {
  requests.push(name)
  return new Blob([name === path ? JSON.stringify({ FileReferences: refs }) : name])
}
const managed = (await readModel(path, controller.signal, asset)).FileReferences
assert.equal(managed.Textures[0], managed.Textures[1])
assert.equal(managed.Motions.Wave[0].Sound, undefined)
assert.deepEqual(requests, [path, '角色 (1)/test.moc3', '角色 (1)/tex/a.png', '角色 (1)/physics.json', '角色 (1)/wave.exp3.json', '角色 (1)/wave.motion3.json'])
const urls = [managed.Moc, ...managed.Textures, managed.Physics, managed.Expressions[0].File, managed.Motions.Wave[0].File]
for (const url of urls) assert.ok(URL.canParse(url) && url.startsWith('blob:'))
assert.equal(await resolveObjectURL(managed.Moc).text(), '角色 (1)/test.moc3')
controller.abort()
for (const url of urls) assert.equal(resolveObjectURL(url), undefined)
for (const file of ['../test', '/etc', 'https://other.invalid/img', 'a\\b', 'a%2fb']) {
  requests.length = 0
  refs.Textures = [file]
  await assert.rejects(readModel(path, new AbortController().signal, asset), /resource/)
  assert.deepEqual(requests, [path])
}
console.log('Live2D 本地及认证清单、静音、动作映射、路径校验和 Blob 回收通过')
