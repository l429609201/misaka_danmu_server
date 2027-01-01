import { useCallback, useEffect, useRef, useState } from 'react'
import api from '@/apis/fetch'

export const petsUrl = '/api/ui/assistant/pets'

// 图片仅从认证接口取得；不把外部链接或任意脚本交给舞台。
export async function fetchPet(key, signal) {
  if (!/^[a-f0-9]{24}$/.test(key)) throw new Error('key')
  const { data } = await api.get(`${petsUrl}/${key}`, {}, { signal, timeout: 8000 })
  if (data.key !== key || !data.images?.idle || !Object.values(data.images).every(
    src => typeof src === 'string' && /^data:image\/webp;base64,[a-zA-Z0-9+/]+=*$/.test(src)
  )) throw new Error('images')
  // 合法的 Base64 也可能是损坏的图片，先确认待机图可显示再切换角色。
  const idle = new Image()
  idle.src = data.images.idle
  await idle.decode()
  return data
}

export function useAppearance(enabled, inline = false) {
  const [pet, setPet] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [failed, setFailed] = useState(false)
  const request = useRef(null)
  const last = useRef(0)
  const current = useRef(null)
  const showingPreviews = useRef(false)
  const reload = useCallback(async (previews = false) => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    showingPreviews.current = previews
    last.current = Date.now()
    try {
      const { data } = await api.get(petsUrl, { previews }, { signal: controller.signal, timeout: 5000 })
      if (request.current !== controller) return
      // 选择器关闭后才返回的刷新请求，不应继续持有整套预览图。
      setCatalog(showingPreviews.current ? data : { ...data, items: [] })
      // 绑定不覆盖原选择；取消绑定后自动恢复个人形象。
      const key = data.persona?.pet || (data.selection === 'default' ? data.default : data.selection)
      const version = `${key}:${data.versions?.[key]}`
      if (current.current !== version) {
        const next = key === 'builtin' ? null : await fetchPet(key, controller.signal)
        if (request.current !== controller) return
        current.current = version
        setPet(next)
      }
      setFailed(false)
    } catch {
      if (request.current !== controller) return
      current.current = null
      setPet(null)
      setFailed(true)
    }
  }, [])
  useEffect(() => {
    if (!enabled) {
      current.current = null
      showingPreviews.current = false
      setPet(null)
      setCatalog(null)
      setFailed(false)
      return
    }
    reload(inline)
    // 设置页与悬浮助手各自维护预览；只通知另一实例重新读取已保存的选择。
    const onChanged = event => {
      if (event.detail !== request) reload(showingPreviews.current)
    }
    window.addEventListener('assistant:appearance', onChanged)
    const onFocus = () => { if (Date.now() - last.current > 30000) reload(showingPreviews.current) }
    window.addEventListener('focus', onFocus)
    return () => {
      request.current?.abort()
      request.current = null
      window.removeEventListener('focus', onFocus)
      window.removeEventListener('assistant:appearance', onChanged)
    }
  }, [enabled, inline, reload])
  const refreshAfterSave = () => {
    window.dispatchEvent(new CustomEvent('assistant:appearance', { detail: request }))
    return reload(true)
  }
  const closePicker = () => {
    showingPreviews.current = false
    setCatalog(previous => previous && { ...previous, items: [] })
  }
  return { pet, catalog, failed, reload, refreshAfterSave, closePicker }
}
