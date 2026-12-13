import { useEffect, useState } from 'react'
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

    fetchEventSource('/api/ui/task-status/live', {
      signal: ctrl.signal,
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
        // 返回 undefined 让库自动重连
      },
    })

    return () => ctrl.abort()
  }, [])

  return { data, loading }
}
