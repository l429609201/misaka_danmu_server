import { useEffect, useRef, useState } from 'react'
import { loadCore, readModel } from '../liveModel'
import { loadPetAsset } from '../petAssets'
import { ImageRenderer } from './ImageRenderer'

export function Live2DRenderer({ pet, state, size, visible, onGroups }) {
  const canvas = useRef(null)
  const [stage, setStage] = useState(null)
  const { path, actions } = pet.live
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const node = canvas.current
    setStage(null)
    const fail = () => {
      if (signal.aborted) return
      clearTimeout(timer)
      controller.abort()
      setStage(null)
      onGroups?.(null)
    }
    node.addEventListener('webglcontextlost', fail, { signal })
    const timer = setTimeout(fail, 20000)
    // Core 必须先于适配库初始化；未选择模型时不下载渲染引擎。
    async function start() {
      const load = pet.managed === true ? file => loadPetAsset(pet, file, signal) : undefined
      // 未部署运行库时直接显示备用图，不提前下载整套纹理和动作。
      await loadCore()
      signal.throwIfAborted()
      const json = await readModel(path, signal, load)
      signal.throwIfAborted()
      const { mountLive } = await import('../liveStage')
      signal.throwIfAborted()
      const live = await mountLive(node, json, size, signal)
      if (signal.aborted) return
      clearTimeout(timer)
      setStage(live)
      onGroups?.(live.groups)
    }
    start().catch(fail)
    return () => { clearTimeout(timer); controller.abort() }
  }, [path, pet.key, pet.revision, pet.managed, size, onGroups])
  useEffect(() => { stage?.visible(visible) }, [stage, visible])
  useEffect(() => { if (visible) stage?.play(state, actions) }, [stage, state, actions, visible])
  return <>
    {!stage && <ImageRenderer state={state} size={size} images={pet.images} />}
    <canvas ref={canvas} aria-hidden="true" style={{ display: stage ? 'block' : 'none', pointerEvents: 'none', width: size, height: Math.round(size * 617 / 512) }} />
  </>
}
