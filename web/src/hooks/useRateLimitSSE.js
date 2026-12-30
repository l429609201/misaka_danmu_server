import { useEffect, useState } from 'react'
import { subscribeSSE } from '../apis/sse'

/**
 * 流控状态 SSE 推送 hook
 * 连接 /api/ui/rate-limit/status?stream=true，每秒接收最新流控数据
 * @returns {{ data: object|null, loading: boolean }}
 */
export const useRateLimitSSE = () => {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    return subscribeSSE('/api/ui/rate-limit/status?stream=true', {
      onmessage: event => {
        const raw = event.data?.trim()
        if (!raw) return
        try {
          const parsed = JSON.parse(raw)
          if (parsed.error) {
            setData({ error: parsed.error })
            setLoading(false)
            return
          }
          setData(parsed)
          // 收到实际状态才结束加载，连接注释不等于状态已读取。
          setLoading(false)
        } catch {
          setData({ error: '流控接口返回了无法解析的状态数据' })
          setLoading(false)
        }
      },
      onerror: error => {
        console.error('流控 SSE 连接错误:', error)
        setData({ error: error?.message || '流控状态连接失败，请刷新页面重试' })
        setLoading(false)
      },
    })
  }, [])

  return { data, loading }
}
