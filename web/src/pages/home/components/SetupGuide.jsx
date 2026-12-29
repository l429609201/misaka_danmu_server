import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { Alert, Button, Space, Spin, Tag, Tour } from 'antd'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import { useAtomValue } from 'jotai'
import { userinfoAtom } from '../../../../store/index.js'
import { getSetupStatus } from '@/apis'

const Center = createContext(null)
export const useHealthCenter = () => useContext(Center)
const routes = {
  token: '/bullet?key=token', domain: '/bullet?key=token',
  sources: '/source?key=scrapers', fallback: '/bullet?key=fallback',
}
const steps = Object.keys(routes)
const ready = (data, key) => key === 'fallback' ? data.fallbackMatch || data.fallbackSearch : data[key]

export function SetupProvider({ children }) {
  const { pathname } = useLocation()
  const username = useAtomValue(userinfoAtom)?.username
  const [tab, setTab] = useState(null)
  const [status, setStatus] = useState(null)
  const [revision, setRevision] = useState(0)
  const seen = useRef(false)
  const home = pathname === '/'
  const needsStatus = home || tab === 'setup'
  const check = () => setRevision(n => n + 1)
  useEffect(() => {
    if (!needsStatus || !username) return
    let cancelled = false
    setStatus(null)
    getSetupStatus().then(({ data }) => {
      if (cancelled) return
      if (!data || typeof data.fresh !== 'boolean') throw new Error('配置状态无效')
      setStatus(data)
      // 只记是否展示过，配置结果始终从服务端回读，不保存凭据。
      if (!home || seen.current) return
      seen.current = true
      const key = `setup-seen:${username}`
      try {
        if (localStorage.getItem(key)) return
        localStorage.setItem(key, '1')
      } catch { /* 禁止浏览器存储时仅在本次会话去重 */ }
      if (data.fresh) setTab(current => current || 'setup')
    }).catch(() => { if (!cancelled) setStatus(false) })
    return () => { cancelled = true }
  }, [home, needsStatus, revision, username])

  return <Center.Provider value={{ tab, setTab, status, check, openHealth: () => setTab('health') }}>
    {children}
  </Center.Provider>
}

export function SetupReminder() {
  const { status, setTab, check } = useHealthCenter()
  const { t } = useTranslation()
  if (status === null) return null
  if (!status) return <Alert className="mt-4" type="warning" message={t('diagnostics.loadFailed')}
    action={<Button onClick={check}>{t('diagnostics.refresh')}</Button>} />
  const missing = steps.filter(key => !ready(status, key))
  if (!missing.length) return null
  return <Alert className="mt-4" showIcon type={status.token && status.sources ? 'info' : 'warning'}
    message={<Space wrap><strong>{t('guide.title')} · {4 - missing.length}/4</strong>
      {missing.map(key => <span key={key}>{t(`guide.${key}`)}</span>)}
      <Button size="small" onClick={() => setTab('setup')}>{t('guide.review')}</Button>
    </Space>} />
}

export function SetupGuide() {
  const { status, setTab, check } = useHealthCenter()
  const { t } = useTranslation()
  const navigate = useNavigate()
  if (status === null) return <Spin />
  if (!status) return <Alert type="warning" message={t('diagnostics.loadFailed')}
    action={<Button onClick={check}>{t('diagnostics.refresh')}</Button>} />
  const next = steps.find(key => !ready(status, key))
  return <div className="space-y-3">
    {steps.map((key, index) => <div key={key} className="rounded-lg border border-solid border-gray-400/30 p-3">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <Space wrap><strong>{index + 1}. {t(`guide.${key}`)}</strong>
          <Tag color={ready(status, key) ? 'green' : 'default'}>{t(ready(status, key) ? 'guide.done' : 'guide.pending')}</Tag>
        </Space>
        <Button type={next === key ? 'primary' : 'default'} onClick={() => {
          setTab(null)
          navigate(`${routes[key]}#setup-${key}`)
        }}>{t('guide.configure')}</Button>
      </div>
      <div className="mt-2 text-sm opacity-80">{t(`guide.${key}Hint`)}</div>
      {key === 'fallback' && <div className="mt-2">
        <Tag color={status.fallbackMatch ? 'green' : 'default'}>{t('autoMatch.labelMatchFallback')}: {status.fallbackMatch ? '✓' : '–'}</Tag>
        <Tag color={status.fallbackSearch ? 'green' : 'default'}>{t('autoMatch.labelFallbackSearch')}: {status.fallbackSearch ? '✓' : '–'}</Tag>
      </div>}
    </div>)}
    <Space wrap><Button onClick={check}>{t('diagnostics.refresh')}</Button>
      <Button onClick={() => setTab(null)}>{t(next ? 'guide.later' : 'guide.finish')}</Button></Space>
  </div>
}

// 路由切换、异步表单加载完成后再定位，避免遮罩落在骨架屏或隐藏的标签页上。
export function SetupHint({ step }) {
  const { hash, pathname, search } = useLocation()
  const navigate = useNavigate()
  const { tab, setTab } = useHealthCenter()
  const { t } = useTranslation()
  const active = !tab && hash === `#setup-${step}`
  const [target, setTarget] = useState(null)
  useEffect(() => {
    if (!active) return
    let timer
    let attempts = 0
    const locate = () => {
      const el = document.querySelector(`[data-setup="${step}"]`)
      if (!el?.getClientRects().length) {
        // 加载失败时停止轮询，回到清单让用户重试。
        if (++attempts >= 100) {
          navigate(pathname + search, { replace: true })
          setTab('setup')
        } else timer = setTimeout(locate, 150)
        return
      }
      el.scrollIntoView({ block: 'center', behavior: 'instant' })
      setTarget(el)
    }
    // 等上一页弹窗退出并释放滚动锁。
    timer = setTimeout(locate, 350)
    return () => { clearTimeout(timer); setTarget(null) }
  }, [active, step, setTab, navigate, pathname, search])
  if (!active || !target) return null
  const index = steps.indexOf(step)
  const close = () => navigate(pathname + search, { replace: true })
  const go = key => navigate(`${routes[key]}#setup-${key}`, { replace: true })
  // 低于表单弹窗层级，点击新增 Token 或加载资源后仍可继续操作。
  return <Tour open zIndex={980} onClose={close} disabledInteraction={false}
    gap={{ offset: 6, radius: 8 }} scrollIntoViewOptions={{ block: 'center', behavior: 'instant' }}
    steps={[{ target, title: `${index + 1}/${steps.length} · ${t(`guide.${step}`)}`,
      description: t(`guide.${step}Hint`), style: { width: 'min(360px, 92vw)' } }]}
    actionsRender={() => <Space size={6} wrap>
      {index > 0 && <Button size="small" onClick={() => go(steps[index - 1])}>{t('common.prev')}</Button>}
      {index < steps.length - 1 && <Button size="small" type="primary" onClick={() => go(steps[index + 1])}>{t('common.next')}</Button>}
      <Button size="small" type={step === 'fallback' ? 'primary' : 'link'} onClick={() => {
        close()
        setTab('setup')
      }}>{t('guide.recheck')}</Button>
    </Space>} />
}
