import { useEffect, useState } from 'react'
import Cookies from 'js-cookie'
import { fetchEventSource } from '@microsoft/fetch-event-source'

/**
 * 连接 /api/ui/task-status/live，每秒接收最新任务执行状态
 * 返回格式：{running: [{taskId, title}], pendingCount, pausedCount}
 */
export const useTaskStatusSSE = () => {
  const [data, setData] = useState({
    running: [],
    pendingCount: 0,
    pausedCount: 0,
  })
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    const ctrl = new AbortController()

    // 每次发起/重连都从 cookie 读取最新 token（布局层续期后无需重建连接）。
    const fetchWithAuth = (input, init = {}) => {
      const token = Cookies.get('danmu_token')
      const headers = { ...(init.headers || {}), accept: 'text/event-stream' }
      if (token) {
        headers.Authorization = `Bearer ${token}`
      } else {
        delete headers.Authorization
      }
      return window.fetch(input, {
        ...init,
        headers,
        credentials: 'include',
      })
    }

    fetchEventSource('/api/ui/task-status/live', {
      signal: ctrl.signal,
      fetch: fetchWithAuth,
      onopen: async response => {
        if (!response.ok) {
          const error = new Error(`任务状态 SSE 连接失败: HTTP ${response.status}`)
          error.status = response.status
          throw error
        }
        const contentType = response.headers.get('content-type') || ''
        if (contentType.split(';')[0].trim().toLowerCase() !== 'text/event-stream') {
          throw new Error(`任务状态接口响应类型异常: ${contentType || '未提供 Content-Type'}`)
        }
      },
      onmessage(ev) {
        try {
          const parsed = JSON.parse(ev.data)
          setData(parsed)
          setLoading(false)
        } catch (err) {
          console.error('解析任务状态 SSE 失败:', err)
        }
      },
      onerror(err) {
        console.error('任务状态 SSE 连接错误:', err)
        setLoading(false)
        // 401/403 时放慢重连，避免未登录或鉴权失败时每秒一次请求风暴；
        // 下一次请求会重新读取 cookie，续期或重新登录后可自动恢复。
        if (err?.status === 401 || err?.status === 403) {
          return 10000
        }
        return 5000
      },
    }).catch(err => {
      if (!ctrl.signal.aborted) {
        console.error('任务状态 SSE 流错误:', err)
        setLoading(false)
      }
    })

    return () => ctrl.abort()
  }, [])

  return { data, loading }
}
