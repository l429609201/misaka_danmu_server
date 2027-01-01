import { useEffect, useRef, useState } from 'react'
import { loadPetAsset } from '../petAssets'
import { codexAction, codexGroups, playCodex } from './codex'
import { ImageRenderer } from './ImageRenderer'

/** 图集只在素材切换时解码，预览调整动作不会重新请求文件。 */
export function CodexRenderer({ pet, state, size, visible, interacting, onGroups }) {
  const canvas = useRef(null)
  const [image, setImage] = useState(null)
  const { version, actions, randomIdle } = pet.codex
  const action = codexAction(state, actions)
  const directionalDrag = state === 'drag' && !codexGroups.includes(actions?.drag)
  const allowRandom = randomIdle !== false && !interacting && action === 'idle'
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    let url
    const load = async () => {
      const blob = await loadPetAsset(pet, 'spritesheet.webp', signal)
      signal.throwIfAborted()
      const sheet = new Image()
      url = URL.createObjectURL(blob)
      sheet.src = url
      await sheet.decode()
      signal.throwIfAborted()
      if (![1, 2].includes(version) || sheet.naturalWidth !== 1536 || sheet.naturalHeight !== (version === 2 ? 2288 : 1872)) throw new Error('spritesheet')
      setImage(sheet)
      onGroups?.(codexGroups)
    }
    const release = () => {
      if (url) URL.revokeObjectURL(url)
      url = undefined
    }
    load().catch(() => {
      if (!signal.aborted) onGroups?.(null)
    }).finally(release)
    return () => { controller.abort(); release() }
  }, [pet.key, pet.revision, version, onGroups])

  useEffect(() => {
    if (!image || !visible) return
    const media = window.matchMedia('(prefers-reduced-motion: reduce)')
    let stop
    const play = () => {
      stop?.()
      stop = playCodex(canvas.current, image, {
        state, action, gaze: version === 2, reduced: media.matches, randomIdle: allowRandom, directionalDrag,
      })
    }
    play()
    media.addEventListener('change', play)
    return () => { stop?.(); media.removeEventListener('change', play) }
  }, [image, visible, state, action, version, allowRandom, directionalDrag])

  if (!image) return <ImageRenderer state={state} size={size} images={pet.images} />
  return <canvas ref={canvas} width={192} height={208} aria-hidden="true"
    style={{ display: 'block', pointerEvents: 'none', width: size, height: Math.round(size * 617 / 512), objectFit: 'contain' }} />
}
