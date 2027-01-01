// Codex 的行顺序、有效列数、帧间隔（毫秒）和循环标志；行尾空白不能播放。
const rows = {
  idle: [6, 360, true],
  'running-right': [8, 140, true],
  'running-left': [8, 140, true],
  waving: [4, 160, false],
  jumping: [5, 160, false],
  failed: [8, 180, false],
  waiting: [6, 220, true],
  running: [6, 160, true],
  review: [6, 180, false],
}
export const codexGroups = Object.keys(rows)
const defaults = {
  queued: 'waiting', working: 'running', paused: 'waiting', thinking: 'waiting', tool: 'running',
  happy: 'jumping', sad: 'failed', surprised: 'review', greeting: 'waving', talking: 'running',
  tap: 'waving', drag: 'running-right',
}

/** 无效自定义映射按状态回退，而不是索引未知的图集行。 */
export function codexAction(state, actions) {
  return [actions?.[state], state, defaults[state]].find(name => codexGroups.includes(name)) || 'idle'
}

/** V2 末两行按正上方为零度、顺时针递增的 16 个方向排布。 */
export function lookFrame(dx, dy) {
  return 72 + (Math.round(Math.atan2(dx, -dy) * 8 / Math.PI) + 16) % 16
}

/** 单个播放器只持有一个换帧定时器；隐藏或减少动态时由调用方停止。 */
export function playCodex(canvas, image, { state, action, gaze, randomIdle, reduced, directionalDrag }) {
  const ctx = canvas.getContext('2d')
  let timer, idleTimer, lastFrame, active, column
  const draw = frame => {
    if (frame === lastFrame) return
    lastFrame = frame
    ctx.clearRect(0, 0, 192, 208)
    ctx.drawImage(image, frame % 8 * 192, Math.floor(frame / 8) * 208, 192, 208, 0, 0, 192, 208)
  }
  const advance = () => {
    const [count, interval, loop] = rows[active]
    if (column === count) {
      if (!loop) active = 'idle'
      column = 0
      if (!loop) return advance()
    }
    draw(codexGroups.indexOf(active) * 8 + column++)
    if (!reduced) timer = setTimeout(advance, interval)
  }
  const start = name => {
    clearTimeout(timer)
    active = name
    column = 0
    advance()
  }
  start(action)
  if (reduced) return
  const controller = new AbortController()
  if (state === 'idle' && randomIdle) {
    const schedule = () => {
      idleTimer = setTimeout(() => {
        start(Math.random() < 0.5 ? 'waving' : 'jumping')
        schedule()
      }, 12000 + Math.random() * 18000)
    }
    schedule()
  }
  if ((gaze && state === 'idle' && action === 'idle') || directionalDrag) {
    window.addEventListener('pointermove', event => {
      if (directionalDrag) {
        const next = event.movementX < 0 ? 'running-left' : 'running-right'
        if (event.movementX && active !== next) start(next)
        return
      }
      if (event.pointerType === 'touch' || active !== 'idle') return
      const rect = canvas.getBoundingClientRect()
      const dx = event.clientX - rect.left - rect.width / 2
      const dy = event.clientY - rect.top - rect.height / 2
      if (Math.hypot(dx, dy) < rect.width * 0.1) return
      clearTimeout(timer)
      draw(lookFrame(dx, dy))
      timer = setTimeout(() => start('idle'), 1100)
    }, { signal: controller.signal, passive: true })
  }
  return () => {
    controller.abort()
    clearTimeout(timer)
    clearTimeout(idleTimer)
  }
}
