/**
 * 分层渲染器（LayeredRenderer）
 * ------------------------------------------------------------
 * 用于 idle 状态：本体（眼珠已涂成眼白）打底 + 独立眼睛层叠加，
 * 眼睛层随鼠标小幅移动，眨眼时以闭眼画层遮住眼白。
 * 旧版定位参数和拆层素材仅在本渲染器中引用，避免默认舞台打包两套素材。
 *
 * 与 ImageRenderer 接口保持一致（state/size/className），可被 PetStage 无缝调用。
 */
import { useEffect, useRef } from 'react'
import bodyImg from '@/assets/assistant/parts/人物本体.webp'
import eyesImg from '@/assets/assistant/parts/眼睛.webp'
import lids from '@/assets/assistant/parts/lids.webp'

const eyeWidthRatio = 170 / 512, eyeAspect = 49 / 170
const cx = 34.5, cy = 34.5, followAmp = 1.5

export function LayeredRenderer({ size = 120, className = '' }) {

  const stageRef = useRef(null)
  const eyesRef = useRef(null)
  const lidsRef = useRef(null)
  // 目标位移与当前位移（rAF 平滑插值）
  const target = useRef({ x: 0, y: 0 })
  const cur = useRef({ x: 0, y: 0 })

  // 眼睛层布局：按舞台实际宽度等比换算尺寸与居中定位
  const layout = () => {
    const stage = stageRef.current
    const eyes = eyesRef.current
    if (!stage || !eyes) return
    const sw = stage.clientWidth
    const sh = stage.clientHeight || sw * (617 / 512)
    const ew = sw * eyeWidthRatio
    const eh = ew * eyeAspect
    eyes.style.width = `${ew}px`
    eyes.style.left = `${(sw * cx) / 100 - ew / 2}px`
    eyes.style.top = `${(sh * cy) / 100 - eh / 2}px`
  }

  useEffect(() => {
    layout()
    const onResize = () => layout()
    window.addEventListener('resize', onResize)

    // 鼠标停止后结束补间，不再让待命角色常驻每帧刷新。
    let raf = 0
    const applyEyes = () => {
      if (eyesRef.current) {
        eyesRef.current.style.transform =
          `translate(${cur.current.x}px, ${cur.current.y}px)`
      }
    }
    const tick = () => {
      cur.current.x += (target.current.x - cur.current.x) * 0.12
      cur.current.y += (target.current.y - cur.current.y) * 0.12
      applyEyes()
      if (Math.abs(target.current.x - cur.current.x) > 0.02 ||
          Math.abs(target.current.y - cur.current.y) > 0.02) {
        raf = requestAnimationFrame(tick)
      } else {
        raf = 0
      }
    }

    const onMove = e => {
      const stage = stageRef.current
      if (!stage) return
      const r = stage.getBoundingClientRect()
      const centerX = r.left + r.width / 2
      const centerY = r.top + (r.height * cy) / 100
      const dx = (e.clientX - centerX) / window.innerWidth
      const dy = (e.clientY - centerY) / window.innerHeight
      target.current.x = Math.max(-1, Math.min(1, dx * 2)) * followAmp
      target.current.y = Math.max(-1, Math.min(1, dy * 2)) * followAmp
      if (!raf) raf = requestAnimationFrame(tick)
    }
    window.addEventListener('mousemove', onMove)

    let blinkTimer = 0
    let blinkResetTimer = 0
    const scheduleBlink = () => {
      blinkTimer = setTimeout(() => {
        if (!lidsRef.current?.naturalWidth) return scheduleBlink()
        lidsRef.current.style.opacity = '1'
        eyesRef.current.style.opacity = '0'
        blinkResetTimer = setTimeout(() => {
          lidsRef.current.style.opacity = '0'
          eyesRef.current.style.opacity = '1'
        }, 110)
        scheduleBlink()
      }, 2500 + Math.random() * 2500)
    }
    scheduleBlink()

    return () => {
      window.removeEventListener('resize', onResize)
      window.removeEventListener('mousemove', onMove)
      cancelAnimationFrame(raf)
      clearTimeout(blinkTimer)
      clearTimeout(blinkResetTimer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <div
      ref={stageRef}
      className={`assistant-pet-layered ${className}`}
      style={{ position: 'relative', width: size, height: 'auto' }}
    >
      <img
        src={bodyImg}
        alt="assistant"
        draggable={false}
        className="assistant-pet-img is-visible"
        style={{ width: '100%', height: 'auto', display: 'block' }}
        onLoad={layout}
        onError={e => { e.currentTarget.style.visibility = 'hidden' }}
      />
      <img
        ref={eyesRef}
        src={eyesImg}
        alt=""
        draggable={false}
        style={{
          position: 'absolute',
          transformOrigin: 'center center',
          pointerEvents: 'none',
        }}
        onLoad={layout}
      />
      <img ref={lidsRef} src={lids} alt="" draggable={false}
        style={{ position: 'absolute', inset: 0, width: '100%', opacity: 0 }} />
    </div>
  )
}
