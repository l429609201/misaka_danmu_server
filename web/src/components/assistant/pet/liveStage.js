import { Application, Assets } from 'pixi.js'
import { Live2DModel, MotionPriority } from '@jannchie/pixi-live2d-display/cubism4'
import { motionGroup } from './liveModel'

// 预览和悬浮窗可能同时使用同一张纹理，最后一个实例退出时才卸载。
const users = new Map()
export async function mountLive(canvas, json, size, signal) {
  const app = new Application()
  const height = Math.round(size * 617 / 512)
  const textures = json.FileReferences.Textures.map(file => new URL(file, json.url).href)
  const groups = Object.keys(json.FileReferences.Motions || {}).filter(key => json.FileReferences.Motions[key].length)
  let model, ready = false, disposed = false
  const dispose = () => {
    if (disposed) return
    disposed = true
    model?.destroy()
    if (ready) app.destroy(false)
    for (const url of textures) {
      const remaining = users.get(url) - 1
      if (remaining) users.set(url, remaining)
      else {
        users.delete(url)
        if (Assets.cache.has(url)) Assets.unload(url).catch(() => {})
      }
    }
  }
  for (const url of textures) users.set(url, (users.get(url) || 0) + 1)
  try {
    await app.init({ canvas, width: size, height, resolution: Math.min(devicePixelRatio, 2), backgroundAlpha: 0,
      preference: 'webgl', autoStart: false, sharedTicker: false })
    ready = true
    signal.throwIfAborted()
    app.ticker.maxFPS = 30
    model = await Live2DModel.from(json, { autoUpdate: false, autoInteract: false })
    signal.throwIfAborted()
    model.scale.set(Math.min(size / model.width, height / model.height))
    model.position.set((size - model.width) / 2, height - model.height)
    app.stage.addChild(model)
    let talking = false
    app.ticker.add(() => {
      // 文字流只模拟开合节奏，不读取麦克风。
      if (talking) model.setLipSyncValue(0.35 + 0.25 * Math.sin(performance.now() / 67))
      model.update(app.ticker.deltaMS)
    })
    window.addEventListener('pointermove', event => {
      if (!app.ticker.started) return
      const rect = canvas.getBoundingClientRect()
      model.focus(event.clientX - rect.left, event.clientY - rect.top)
    }, { signal, passive: true })
    signal.addEventListener('abort', dispose, { once: true })
    // 静止模式只绘制首帧，恢复动态时再启动当前可见的舞台。
    const media = window.matchMedia('(prefers-reduced-motion: reduce)')
    let visible = false
    const sync = () => {
      if (disposed) return
      if (visible && !media.matches) app.start()
      else {
        app.stop()
        if (visible) app.render()
      }
    }
    media.addEventListener('change', sync, { signal })
    return {
      groups,
      visible: show => { visible = show; sync() },
      play(state, actions) {
        if (disposed) return
        talking = state === 'talking'
        if (!talking) model.setLipSyncValue(0)
        const manager = model.internalModel.motionManager
        const idle = motionGroup(groups, actions, 'idle') || 'Idle'
        // 点击反馈仅持续 320ms；回到待机时让已触发的动作自然播完。
        if (state === 'idle' && manager.groups.idle === idle) return
        manager.groups.idle = idle
        const group = motionGroup(groups, actions, state)
        if (group) model.motion(group, undefined, MotionPriority.FORCE).catch(() => {})
        else if (state !== 'tap') manager.stopAllMotions()
      },
    }
  } catch (error) {
    dispose()
    throw error
  }
}
