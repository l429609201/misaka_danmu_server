import { ErrorBoundary } from 'react-error-boundary'
import { ErrorFallback } from '../components/ErrorFallback.jsx'
import { Outlet } from 'react-router-dom'
import { useEffect, useState } from 'react'
import { Header, getSidebarWidth } from './Header.jsx'
import HealthCenter from '@/pages/home/components/HealthOverview'
import { AssistantWidget } from '../components/assistant/AssistantWidget.jsx'
import { useAtomValue, useSetAtom } from 'jotai'
import { isMobileAtom, userinfoAtom, sidebarCollapsedAtom } from '../../store/index.js'
import { getUserInfo } from '../apis/index.js'
import { renewWhitelistSession, goToLogin } from '../apis/fetch.js'
import { useAnchorScroll } from '../hooks/useAnchorScroll.js'
import classNames from 'classnames'
import Cookies from 'js-cookie'

export const Layout = () => {
  const setUserinfo = useSetAtom(userinfoAtom)
  const isMobile = useAtomValue(isMobileAtom)
  // 桌面端内容区需给左侧边栏让出宽度
  const sidebarCollapsed = useAtomValue(sidebarCollapsedAtom)
  const [isAuthenticating, setIsAuthenticating] = useState(true)

  // 全功能搜索：监听 location.hash，跳转后滚动到目标功能区块并高亮
  useAnchorScroll()

  useEffect(() => {
    let disposed = false
    let timer
    let checking = false
    // Cookie 到期没有浏览器事件；按 JWT 到期时间唤醒，切回标签页时也重新检查。
    const check = async (initial = false) => {
      if (disposed || checking) return
      checking = true
      clearTimeout(timer)
      try {
        const expiry = token => {
          try {
            const payload = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')
            return Number(JSON.parse(atob(payload)).exp) * 1000 || 0
          } catch { return 0 }
        }
        if (expiry(Cookies.get('danmu_token')) <= Date.now()) await renewWhitelistSession()
        if (disposed) return
        if (initial) {
          const { data } = await getUserInfo()
          if (disposed) return
          if (!data?.username) throw new Error('未取得登录用户')
          setUserinfo(data)
          setIsAuthenticating(false)
        }
        const remaining = expiry(Cookies.get('danmu_token')) - Date.now()
        timer = setTimeout(check, Math.max(1000, Math.min(remaining, 2147483647)))
      } catch {
        if (!disposed) {
          setUserinfo(undefined)
          goToLogin()
        }
      } finally { checking = false }
    }
    const onFocus = () => check()
    check(true)
    window.addEventListener('focus', onFocus)
    return () => {
      disposed = true
      clearTimeout(timer)
      window.removeEventListener('focus', onFocus)
    }
  }, [])

  return (
    <ErrorBoundary FallbackComponent={ErrorFallback}>
      {isAuthenticating ? (
        // 认证中显示加载状态
        <div className="flex items-center justify-center min-h-screen">
          <div className="text-center">
            <p className="text-base-text text-lg">正在加载...</p>
          </div>
        </div>
      ) : (
        <HealthCenter>
          <Header />
          <div
            className={classNames({
              // 移动端已去掉底部标签栏，不再预留底部空白
              'w-full min-h-screen px-4 pb-6 pt-16': isMobile,
              'min-h-screen transition-[padding] duration-200': !isMobile,
            })}
            style={isMobile ? undefined : { paddingLeft: getSidebarWidth(sidebarCollapsed) }}
          >
            {isMobile ? <Outlet /> : (
              <div className="max-w-[1400px] mx-auto pt-18 pb-10 px-8">
                <Outlet />
              </div>
            )}
          </div>
          {/* 全局看板娘助手：认证通过后挂载，全站右下角可用 */}
          <AssistantWidget />
        </HealthCenter>
      )}
    </ErrorBoundary>
  )
}
