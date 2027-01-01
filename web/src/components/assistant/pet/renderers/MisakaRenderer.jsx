import { useEffect, useRef, useState } from 'react'
import atlas from '@/assets/assistant/motion/misaka-rig.webp'

const clamp = x => Math.max(-1, Math.min(1, x))
const follow = (from, to, dt, tau) => from + (to - from) * (1 - Math.exp(-dt / tau))

// 从下颌到肩部连续衰减歪头角度，整个区域取样同一张原画，不拼接发根。
function bend(y) {
  const t = Math.max(0, Math.min(1, (y - 270) / 110))
  return 1 - t * t * (3 - 2 * t)
}

function paint(ctx, image, pose, time, blink) {
  const { gazeX, gazeY, headX, headY, tilt, breath, hair, mouth } = pose
  const x = headX * 1.6 + Math.sin(time * 1.6) * 0.6
  const y = headY * 1.5
  ctx.clearRect(0, 0, 512, 617)
  const transform = weight => {
    ctx.translate(190, 579)
    ctx.rotate(headX * 0.009)
    ctx.scale(1, 1 + breath * 0.009)
    ctx.translate(x * weight, -294 + y * weight)
    // 惯性作用于头肩之间的过渡区，不再单独拉开发根。
    ctx.rotate((tilt + hair * (1 - weight) * 0.002) * weight)
    ctx.translate(-190, -285)
  }
  // 按画布物理像素裁剪，避免缩放时相邻条带的半透明边缘叠成横线。
  const scale = ctx.canvas.height / 617
  const start = Math.max(1, Math.round(270 * scale)), end = Math.round(380 * scale)
  const step = Math.max(1, Math.round(2 * scale))
  for (let top = 0; top < ctx.canvas.height;) {
    const bottom = top === 0 ? start : top >= end ? ctx.canvas.height : Math.min(end, top + step)
    ctx.save()
    ctx.beginPath()
    ctx.rect(0, top / scale, 512, (bottom - top) / scale)
    ctx.clip()
    transform(bend((top + bottom) / (2 * scale)))
    const from = Math.max(0, Math.floor(top / scale) - 32)
    const height = Math.min(617, Math.ceil(bottom / scale) + 32) - from
    ctx.drawImage(image, 0, from, 512, height, 0, from, 512, height)
    ctx.restore()
    top = bottom
  }

  ctx.save()
  transform(1)
  ctx.globalAlpha = 1 - blink
  ctx.drawImage(image, 520, 0, 195, 80, 80 + gazeX * 5, 170 + gazeY * 3, 195, 80)
  ctx.globalAlpha = blink
  ctx.drawImage(image, 520, 90, 195, 80, 80, 170, 195, 80)
  ctx.globalAlpha = Math.max(0, 1 - mouth * 4)
  ctx.drawImage(image, 520, 180, 50, 35, 150, 240, 50, 35)
  ctx.globalAlpha = Math.min(1, mouth * 5)
  const height = 5 + mouth * 30
  ctx.drawImage(image, 580, 180, 50, 35, 150, 257 - height / 2, 50, height)
  ctx.restore()
}

/** 内置御坂的实时分层模型；不依赖外部 Cubism 运行库。 */
export function MisakaRenderer({ state, size, fallback }) {
  const canvas = useRef(null)
  const action = useRef(state)
  const [ready, setReady] = useState(false)
  useEffect(() => { action.current = state }, [state])

  useEffect(() => {
    setReady(false)
    const node = canvas.current
    const ctx = node.getContext('2d')
    if (!ctx) return
    ctx.setTransform(node.width / 512, 0, 0, node.height / 617, 0, 0)
    const image = new Image()
    const pose = { gazeX: 0, gazeY: 0, headX: 0, headY: 0, tilt: 0, breath: 0, hair: 0, mouth: 0 }
    let targetX = 0, targetY = 0, speed = 0, last = 0, frame = 0, disposed = false
    let time = 0, nextBlink = 2.5 + Math.random() * 2
    const look = event => {
      const bounds = node.getBoundingClientRect()
      targetX = clamp((event.clientX - bounds.left - bounds.width * 0.345) / 280)
      targetY = clamp((event.clientY - bounds.top - bounds.height * 0.345) / 230)
    }
    const reset = () => { targetX = 0; targetY = 0 }
    const tick = now => {
      if (disposed) return
      frame = requestAnimationFrame(tick)
      if (last && now - last < 1000 / 30 - 1) return
      const dt = last ? Math.min(0.06, (now - last) / 1000) : 1 / 30
      last = now
      time += dt
      const thinking = action.current === 'thinking' || action.current === 'queued'
      const talking = action.current === 'talking'
      const focusX = thinking ? -0.5 : targetX
      const focusY = thinking ? -0.7 : targetY
      pose.gazeX = follow(pose.gazeX, focusX, dt, 0.065)
      pose.gazeY = follow(pose.gazeY, focusY, dt, 0.065)
      pose.headX = follow(pose.headX, focusX, dt, 0.24)
      pose.headY = follow(pose.headY, focusY, dt, 0.24)
      pose.tilt = follow(pose.tilt, thinking ? -0.048 : pose.headX * 0.032, dt, 0.2)
      pose.breath = (1 - Math.cos(time * 1.85)) / 2
      // 头肩带阻尼回弹；手和衣袖不参与柔性变形。
      speed += (Math.sin(time * 2) * 2 - pose.headX * 6 - pose.hair) * 60 * dt
      speed *= Math.exp(-9 * dt)
      pose.hair += speed * dt
      const syllable = (0.5 + Math.sin(time * 23) * 0.5) * (0.7 + Math.sin(time * 8) * 0.3)
      pose.mouth = follow(pose.mouth, talking ? syllable : 0, dt, 0.036)
      if (time > nextBlink + 0.12) nextBlink = time + 2.5 + Math.random() * 2.5
      const blink = Math.max(0, Math.min(1, (0.12 - Math.abs(time - nextBlink)) / 0.07))
      paint(ctx, image, pose, time, blink)
    }
    image.onload = () => {
      if (disposed) return
      tick(performance.now())
      setReady(true)
      window.addEventListener('pointermove', look)
      window.addEventListener('blur', reset)
      document.addEventListener('pointerleave', reset)
    }
    image.src = atlas
    return () => {
      disposed = true
      image.onload = null
      cancelAnimationFrame(frame)
      window.removeEventListener('pointermove', look)
      window.removeEventListener('blur', reset)
      document.removeEventListener('pointerleave', reset)
    }
  }, [size])

  const height = Math.round(size * 617 / 512)
  // 小卡片使用双倍采样，避免低像素密度屏幕丢失眼睛和发丝细节。
  const ratio = size <= 104 ? 2 : Math.min(2, window.devicePixelRatio || 1)
  return <div className="assistant-pet-layered" data-builtin-action={state} style={{ position: 'relative', width: size, height }}>
    {!ready && <img src={fallback} draggable={false} alt="" style={{ width: size, height, objectFit: 'contain' }} />}
    <canvas ref={canvas} aria-hidden="true" className="assistant-pet-img is-visible"
      width={Math.round(size * ratio)} height={Math.round(height * ratio)}
      style={{ position: 'absolute', inset: 0, width: size, height }} />
  </div>
}
