// Core 只从管理员部署的固定地址加载，绝不执行模型包内的脚本。
const root = '/static/live2d/'
let core
export function loadCore() {
  if (window.Live2DCubismCore) return Promise.resolve()
  if (!core) core = new Promise((resolve, reject) => {
    const script = document.createElement('script')
    const fail = () => { script.remove(); core = null; reject(new Error('Cubism Core')) }
    script.src = root + 'live2dcubismcore.min.js'
    script.onload = () => window.Live2DCubismCore ? resolve() : fail()
    script.onerror = fail
    document.head.appendChild(script)
  })
  return core
}

function safePath(path) {
  return typeof path === 'string' && !/[%?#:\\\p{Cc}]/u.test(path) &&
    path.split('/').every(part => part.trim() && !/^\.{1,2}$/.test(part.trim()))
}

/** 收集渲染引擎会读取的文件槽位，静态和认证模型使用同一份清单契约。 */
function resourceSlots(refs) {
  const slots = [[refs, 'Moc']]
  if (!Array.isArray(refs.Textures) || !refs.Textures.length) throw new Error('textures')
  refs.Textures.forEach((_, i) => slots.push([refs.Textures, i]))
  for (const key of ['Pose', 'Physics', 'UserData', 'DisplayInfo']) if (refs[key] != null) slots.push([refs, key])
  for (const entry of refs.Expressions || []) slots.push([entry, 'File'])
  for (const entries of Object.values(refs.Motions || {})) {
    for (const entry of entries) {
      slots.push([entry, 'File'])
      // 助手不自动播放模型附带的音频。
      delete entry.Sound
    }
  }
  return slots
}

/** 认证素材不暴露令牌给 Pixi；同一资源仅取一次，动作延迟播放期间保持 URL 有效。 */
export async function readModel(path, signal, loadAsset) {
  if (!safePath(path) || !path.endsWith('.model3.json')) throw new Error('path')
  const url = new URL(root + path, location.origin)
  if (!loadAsset) {
    if (!/^[\p{L}\p{N}_ .\/-]+$/u.test(path)) throw new Error('path')
    const response = await fetch(url, { signal, redirect: 'error' })
    if (!response.ok) throw new Error('model')
    const json = await response.json()
    for (const [object, key] of resourceSlots(json.FileReferences)) {
      const file = object[key]
      if (typeof file !== 'string' || !file || /[%?#:\\]/.test(file) || !new URL(file, url).href.startsWith(location.origin + root)) throw new Error('resource')
    }
    return { ...json, url: url.href }
  }
  const json = JSON.parse(await (await loadAsset(path)).text())
  const directory = path.slice(0, path.lastIndexOf('/') + 1)
  const slots = resourceSlots(json.FileReferences)
  const files = new Map()
  for (const [object, key] of slots) {
    const file = object[key]
    if (typeof file !== 'string' || !safePath(file.replace(/^(\.\/)+/, ''))) throw new Error('resource')
    object[key] = directory + file.replace(/^(\.\/)+/, '')
    files.set(object[key], null)
  }
  signal.throwIfAborted()
  const release = () => {
    for (const value of files.values()) if (value) URL.revokeObjectURL(value)
    files.clear()
  }
  signal.addEventListener('abort', release, { once: true })
  try {
    const paths = [...files.keys()]
    // 批次完成后再创建 URL，避免同批部分失败时遗留异步回调创建的 URL。
    for (let i = 0; i < paths.length; i += 6) {
      const batch = paths.slice(i, i + 6)
      const blobs = await Promise.all(batch.map(file => loadAsset(file)))
      signal.throwIfAborted()
      blobs.forEach((blob, index) => files.set(batch[index], URL.createObjectURL(blob)))
    }
    for (const [object, key] of slots) object[key] = files.get(object[key])
  } catch (error) {
    release()
    throw error
  }
  return { ...json, url: url.href }
}

export function motionGroup(groups, actions, state) {
  const alias = { tap: 'TapBody', drag: 'Surprised', working: 'Thinking', tool: 'Thinking', queued: 'Thinking', greeting: 'Greet', talking: 'Talk' }
  for (const name of [actions?.[state], state, alias[state]]) {
    const match = name && (groups.includes(name) ? name : groups.find(group => group.toLowerCase() === name.toLowerCase()))
    if (match) return match
  }
}
