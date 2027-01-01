/**
 * 形象舞台（PetStage）
 * ------------------------------------------------------------
 * 参考 MoviePilot 的 AgentPetStage.vue。
 * 职责：作为看板娘形象的容器，负责"伪动效"（呼吸浮动、说话时轻微弹动），
 * 并把当前 state 交给可插拔渲染器绘制。切换 Live2D 时只需换掉这里的渲染器。
 */
import { useEffect, useState } from 'react'
import { ImageRenderer } from './renderers/ImageRenderer'
import { BuiltinRenderer } from './renderers/BuiltinRenderer'
import { Live2DRenderer } from './renderers/Live2DRenderer'
import { CodexRenderer } from './renderers/CodexRenderer'

/**
 * @param {string} state 当前情绪状态
 * @param {number} size 渲染尺寸
 * @param {boolean} floating 是否启用呼吸浮动（右下角悬浮时开，面板内可关）
 */
export function PetStage({ state = 'idle', size = 120, floating = true, pet, onGroups, hidden = false, interacting = false }) {
  const [pageVisible, setPageVisible] = useState(() => typeof document === 'undefined' || !document.hidden)
  useEffect(() => {
    const updateVisibility = () => setPageVisible(!document.hidden)
    document.addEventListener('visibilitychange', updateVisibility)
    return () => document.removeEventListener('visibilitychange', updateVisibility)
  }, [])
  const live = pet?.mode === 'live2d' && pet.live?.path
  const codex = pet?.mode === 'codex' && pet.managed === true && pet.codex
  const assetKey = `${pet?.key}:${pet?.revision}`
  // 实时骨架已经驱动呼吸与头部，不再给整个画布叠加浮动。
  const rigged = !pet && ['idle', 'thinking', 'talking', 'queued'].includes(state)
  const animClass = live || codex || rigged ? '' : {
    queued: 'pet-anim-queued',
    working: 'pet-anim-working',
    tool: 'pet-anim-tool',
    paused: 'pet-anim-paused',
    talking: 'pet-anim-talk',
    greeting: 'pet-anim-greet',
    happy: 'pet-anim-celebrate',
    sad: 'pet-anim-concern',
  }[state] || (floating ? 'pet-anim-breathe' : '')

  return (
    <div className={`assistant-pet-stage ${animClass} ${pageVisible ? '' : 'is-page-hidden'}`}>
      {/* 内置动作只适配原画，导入的形象仍使用自己的素材。 */}
      {live ? (
        <Live2DRenderer key={`${assetKey}:${live}:${size}`} pet={pet} state={state} size={size} visible={pageVisible && !hidden} onGroups={onGroups} />
      ) : codex ? (
        <CodexRenderer key={assetKey} pet={pet} state={state} size={size} visible={pageVisible && !hidden} interacting={interacting} onGroups={onGroups} />
      ) : pet ? (
        <ImageRenderer state={state} size={size} images={pet.images} />
      ) : (
        <BuiltinRenderer state={state} size={size} visible={pageVisible && !hidden} interacting={interacting || !floating} />
      )}
    </div>
  )
}
