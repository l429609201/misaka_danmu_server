import { useEffect, useState } from 'react'
import { MisakaRenderer } from './MisakaRenderer'
import { getPetImage } from '../petActions'
import wave from '@/assets/assistant/motion/wave.webp'
import talk from '@/assets/assistant/motion/talk.webp'
import type from '@/assets/assistant/motion/type.webp'
import rub from '@/assets/assistant/motion/rub.webp'
import nap from '@/assets/assistant/motion/nap.webp'
import stretch from '@/assets/assistant/motion/stretch.webp'
import hips from '@/assets/assistant/motion/hips.webp'
import happy from '@/assets/assistant/motion/happy.webp'
import sad from '@/assets/assistant/motion/sad.webp'
import thinking from '@/assets/assistant/motion/thinking.webp'
import surprised from '@/assets/assistant/motion/surprised.webp'

const actions = { greeting: wave, talking: talk, working: type, tool: type, queued: thinking,
  thinking, happy, sad, surprised, rub, nap, stretch, hips, tap: wave }
// 空闲表演不占用任务状态，收到消息或鼠标靠近立即让位。
// 伸展播一轮、揉眼播两轮，在收势帧切换，避免下一轮刚抬手就被截断。
const rest = [[18000, 'stretch'], [19472, 'idle'], [86000, 'rub'], [87872, 'idle'],
  [90000, 'nap'], [95600, 'stretch'], [97072, 'idle']]

export function BuiltinRenderer({ state, size, visible, interacting }) {
  const [pose, setPose] = useState('idle')
  const [reduce, setReduce] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)')
    const update = () => setReduce(query.matches)
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])
  const resting = visible && !reduce && !interacting && state === 'idle'
  useEffect(() => {
    setPose('idle')
    if (!resting) return
    let index = 0, timer
    const schedule = () => {
      const [time, next] = rest[index]
      timer = setTimeout(() => {
        setPose(next)
        index = (index + 1) % rest.length
        schedule()
      }, time - (index ? rest[index - 1][0] : 0))
    }
    schedule()
    return () => clearTimeout(timer)
  }, [resting])
  const action = resting ? pose : state
  if (!visible || reduce) return <img className="assistant-pet-img is-visible" src={getPetImage(state)} alt="" draggable={false}
    style={{ width: size, height: Math.round(size * 617 / 512), objectFit: 'contain' }} />
  // 常态共用同一个骨架，切换说话和思考时保留视线、呼吸和头发惯性。
  if (['idle', 'thinking', 'talking', 'queued', 'paused'].includes(action)) {
    return <MisakaRenderer size={size} state={action} fallback={actions[action] || getPetImage(action)} />
  }
  return <div data-builtin-action={action} style={{ position: 'relative', width: size }}>
    <img className="assistant-pet-img is-visible" src={actions[action] || getPetImage(action)} alt="" draggable={false}
      style={{ width: size, height: Math.round(size * 617 / 512) }} />
    {action === 'nap' && <span className="assistant-sleep" aria-hidden="true">Zᶻ</span>}
  </div>
}
