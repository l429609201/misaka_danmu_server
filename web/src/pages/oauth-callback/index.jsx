/**
 * 通用 OAuth 回调页面
 *
 * 所有来源共用：把回调 URL 上的全部参数原样交给后端 /api/ui/oauth/{provider}/exchange，
 * 由后端对应的 OAuthProvider 解析（授权码 code、Worker 回传的 access_token 等）。
 * 新接入 OAuth 来源只需后端注册 provider，前端无需新增页面。
 */
import { useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { Avatar, Button, Spin, theme } from 'antd'
import { CheckCircleFilled, CloseCircleFilled, UserOutlined } from '@ant-design/icons'
import { useTranslation } from 'react-i18next'
import { exchangeOAuth, getOAuthStatus } from '../../apis'
import { OAUTH_COMPLETE_MESSAGE, getOAuthStateKey } from '../../utils/oauth'

/**
 * @param {object} props
 * @param {string} [props.provider] 旧版专用回调路由传入的固定平台名；通用路由从路径参数读取
 */
export default function OAuthCallback({ provider: fixedProvider }) {
  const { t } = useTranslation()
  const params = useParams()
  const provider = fixedProvider || params.provider
  const [status, setStatus] = useState('loading') // loading | success | error
  const [message, setMessage] = useState('')
  const { token } = theme.useToken()
  const [account, setAccount] = useState(null)
  const [seconds, setSeconds] = useState(null)
  const platform = provider === 'bangumi' ? 'Bangumi' : provider === 'trakt' ? 'Trakt' : provider
  const exchangeStarted = useRef(false)

  useEffect(() => {
    // 防止 StrictMode 重复消费一次性 state
    if (exchangeStarted.current) return
    exchangeStarted.current = true
    const storageKey = getOAuthStateKey(provider)
    const url = new URL(window.location.href)
    // 兼容 Worker 在已有 state 后用第二个问号追加首个令牌字段。
    const query = url.search.slice(1).replace(/(^|&)state=([^&?]+)\?(?=\w+=)/, '$1state=$2&')
    const payload = Object.fromEntries(new URLSearchParams(query))
    // 不让回跳参数继续留在浏览器地址栏与历史记录中。
    window.history.replaceState(window.history.state, '', url.pathname)
    // 部分 Worker 回跳时用 "?xxx=" 直接拼在已含 "?state=" 的地址后，
    // 浏览器会把 state 解析成 "<JWT>?xxx=..."；JWT 不含 "?"，截掉即可还原
    const urlState = (payload.state || '').split('?')[0]
    const state = urlState || sessionStorage.getItem(storageKey)
    sessionStorage.removeItem(storageKey)

    if (payload.error) {
      setStatus('error')
      setMessage(payload.error_description || payload.error)
      return
    }
    if (!state) {
      setStatus('error')
      setMessage(t('oauthCallback.stateMissing'))
      return
    }

    // redirect_uri 必须与发起授权时一致，即当前页面去掉查询参数后的地址
    exchangeOAuth(provider, {
      ...payload,
      state,
      redirect_uri: `${window.location.origin}${window.location.pathname}`,
    })
      .then(res => {
        const data = res.data
        if (data.success) {
          setStatus('success')
          // 资料只用于展示，查询失败不能将已完成的授权改判为失败。
          getOAuthStatus(provider).then(res => {
            const info = res.data || res
            if (info.isAuthenticated) setAccount(info)
          }).catch(() => {})
          try {
            if (window.opener && !window.opener.closed) {
              window.opener.postMessage({ type: OAUTH_COMPLETE_MESSAGE, provider }, window.location.origin)
              setSeconds(5)
            }
          } catch (e) {
            console.error('Failed to notify parent:', e)
          }
        } else {
          setStatus('error')
          setMessage(data.message || t('oauthCallback.authFailed'))
        }
      })
      .catch(err => {
        setStatus('error')
        setMessage(err.response?.data?.detail || err.message || t('oauthCallback.requestFailed'))
      })
  }, [])

  // 由回调窗口管理关闭时机，独立标签页不显示虚假的倒计时。
  useEffect(() => {
    if (seconds === null) return
    if (seconds === 0) {
      window.close()
      setSeconds(null)
      return
    }
    const timer = setTimeout(() => setSeconds(seconds - 1), 1000)
    return () => clearTimeout(timer)
  }, [seconds])

  const busy = status === 'loading'
  const success = status === 'success'
  const accent = busy ? token.colorPrimary : success ? token.colorSuccess : token.colorError
  const title = busy ? 'authorizing' : success ? 'successTitle' : 'failedTitle'
  const name = account?.nickname || account?.providerUsername || account?.username || account?.bangumiUserId
  const expires = account?.expiresAt && new Date(account.expiresAt)

  return (
    <main className="min-h-screen flex items-center justify-center p-4" style={{ color: token.colorText }}>
      <section className="login-panel w-full max-w-md min-w-0 rounded-2xl shadow-lg border p-5 sm:p-7"
        style={{ borderColor: token.colorBorderSecondary, overflowWrap: 'anywhere' }}>
        <header className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2 font-semibold"><img src="/images/logo.png" width="34" alt="" />Misaka</div>
          <span className="text-xs font-medium rounded-full px-3 py-1" style={{ color: token.colorPrimaryText, background: token.colorPrimaryBg }}>{platform} · OAuth</span>
        </header>
        <div className="text-center py-7" role="status" aria-live="polite">
          <div className="inline-flex items-center justify-center rounded-full w-16 h-16 text-4xl"
            style={{ color: accent, background: busy ? token.colorPrimaryBg : success ? token.colorSuccessBg : token.colorErrorBg }}>
            {busy ? <Spin size="large" /> : success ? <CheckCircleFilled /> : <CloseCircleFilled />}
          </div>
          <h1 className="mt-4 mb-2 text-xl font-bold">{t(`oauthCallback.${title}`)}</h1>
          <div className="text-sm" style={{ color: token.colorTextSecondary }}>
            {busy ? t('oauthCallback.wait') : success ? t('oauthCallback.connected', { platform }) : t('oauthCallback.retryHint')}
          </div>
        </div>
        {success && name && (
          <div className="flex items-center gap-3 rounded-xl p-4 mb-5" style={{ background: token.colorFillQuaternary }}>
            <Avatar size={44} className="shrink-0" src={account.avatarUrl} icon={<UserOutlined />} />
            <div className="min-w-0">
              <div className="font-semibold">{name}</div>
              <div className="text-xs mt-1" style={{ color: token.colorTextSecondary }}>
                {account.bangumiUserId && <span className="mr-2">UID {account.bangumiUserId}</span>}
                {expires && !Number.isNaN(expires.getTime()) && t('oauthCallback.expires', { date: expires.toLocaleDateString() })}
              </div>
            </div>
          </div>
        )}
        {status === 'error' && <div className="rounded-xl p-3 text-sm mb-5" style={{ background: token.colorErrorBg, color: token.colorErrorText }}>
          {typeof message === 'string' ? message : t('oauthCallback.requestFailed')}
        </div>}
        {!busy && <Button type="primary" block size="large" onClick={() => window.close()}>
          {t('oauthCallback.closeWindow')}{seconds > 0 && ` (${seconds}s)`}
        </Button>}
      </section>
    </main>
  )
}
