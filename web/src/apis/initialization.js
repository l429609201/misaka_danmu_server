// 初始化不走业务鉴权拦截器，避免旧登录态触发跳转。
export async function startupHealth() {
  const response = await fetch('/api/health', { cache: 'no-store', signal: AbortSignal.timeout(8000) })
  const result = await response.json()
  if (response.ok && ['setup', 'ok'].includes(result.status)) return result
  if (response.status === 503 && ['starting', 'database_unavailable'].includes(result.status)) return result
  throw new Error('Unexpected startup status')
}

export async function startupStatus() {
  return (await startupHealth()).status
}

export async function retryStartup() {
  // 仅请求服务端用已加载的配置重试；并发请求由启动门禁合并。
  const response = await fetch('/api/startup/retry', {
    method: 'POST', headers: { 'X-Startup-Retry': '1' }, signal: AbortSignal.timeout(8000),
  })
  if (![202, 429].includes(response.status)) throw new Error('Retry unavailable')
}

export async function setupRequest(action, code, body = {}) {
  const response = await fetch(`/api/setup/${action}`, {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-Setup-Code': code },
    body: JSON.stringify(body),
  })
  const result = await response.json()
  if (!response.ok && result.detail?.reason) throw Object.assign(new Error('Database check failed'), { diagnostic: result.detail })
  if (!response.ok) throw new Error(result.detail || response.statusText)
  return result
}
