// 初始化不走业务鉴权拦截器，避免旧登录态触发跳转。
export async function startupStatus() {
  const response = await fetch('/api/health', { cache: 'no-store', signal: AbortSignal.timeout(8000) })
  const { status } = await response.json()
  if (response.ok && ['setup', 'ok'].includes(status)) return status
  if (response.status === 503 && ['starting', 'database_unavailable'].includes(status)) return status
  throw new Error('Unexpected startup status')
}

export async function setupRequest(action, code, body = {}) {
  const response = await fetch(`/api/setup/${action}`, {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-Setup-Code': code },
    body: JSON.stringify(body),
  })
  const result = await response.json()
  if (!response.ok) throw new Error(result.detail || response.statusText)
  return result
}
