import { fetchEventSource } from '@microsoft/fetch-event-source'
import Cookies from 'js-cookie'

/** 请求时读取最新会话；无令牌时由后端判断白名单，不发送空 Bearer。 */
export function fetchWithSession(url, options = {}) {
  const headers = new Headers(options.headers)
  const token = Cookies.get('danmu_token')
  if (token) headers.set('Authorization', `Bearer ${token}`)
  return fetch(url, { ...options, headers, mode: 'same-origin' })
}

/** 只打开一次事件流。禁用库的错误重试和切回标签页重放，避免重复执行更新等操作。 */
export async function openEventStream(url, { signal, onopen, onmessage, onclose, onerror, ...options }) {
  if (signal?.aborted) return
  await fetchEventSource(url, {
    ...options,
    signal,
    fetch: fetchWithSession,
    openWhenHidden: true,
    onopen(response) {
      const type = response.headers.get('content-type')?.split(';')[0].trim().toLowerCase()
      if (!response.ok || type !== 'text/event-stream' || !response.body) {
        const error = new Error(response.ok ? '接口未返回有效事件流' : `事件流连接失败: HTTP ${response.status}`)
        error.status = response.status
        throw error
      }
      if (!signal?.aborted) onopen?.(response)
    },
    onmessage(event) {
      // SSE 连接注释和心跳没有数据，不能当作业务消息解析。
      if (!signal?.aborted && event.data?.trim()) onmessage(event)
    },
    onclose() {
      if (!signal?.aborted) onclose?.()
    },
    onerror(error) {
      if (!signal?.aborted) onerror?.(error)
      throw error
    },
  })
}

/** 仅供可重放的只读订阅使用；返回清理函数，同时取消当前请求和待执行的重连。 */
export function subscribeSSE(url, { onopen, onmessage, onerror }) {
  let controller
  let timer
  let delay = 1000
  let retryAt = 0

  const disconnect = () => {
    clearTimeout(timer)
    controller?.abort()
  }
  // 库默认的可见性处理不会清理重试定时器，统一在这里管理，避免恢复时双连接。
  const connect = async () => {
    disconnect()
    if (document.hidden) return
    const remaining = retryAt - Date.now()
    if (remaining > 0) {
      timer = setTimeout(connect, remaining)
      return
    }
    controller = new AbortController()
    const { signal } = controller
    try {
      await openEventStream(url, {
        signal,
        onopen,
        onmessage(event) {
          delay = 1000
          onmessage(event)
        },
      })
      if (!signal.aborted) throw new Error('事件流已断开，正在等待重连')
    } catch (error) {
      if (signal.aborted) return
      // 鉴权失败等待登录或白名单续期，不向认证接口并发发起登录请求。
      if (error.status === 401 || error.status === 403) delay = Math.max(delay, 30000)
      retryAt = Date.now() + delay
      timer = setTimeout(connect, delay)
      delay = Math.min(delay * 2, 60000)
      onerror?.(error)
    }
  }
  document.addEventListener('visibilitychange', connect)
  connect()
  return () => {
    document.removeEventListener('visibilitychange', connect)
    disconnect()
  }
}
