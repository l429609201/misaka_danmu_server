import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { Alert, Button, Space, Spin, Tag } from 'antd'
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

// 目标锚点与操作提示放在一起，避免跳转后用户找不到下一步。
export function SetupHint({ step }) {
  const { hash, pathname, search } = useLocation()
  const navigate = useNavigate()
  const { setTab } = useHealthCenter()
  const { t } = useTranslation()
  if (hash !== `#setup-${step}`) return null
  return <div id={`setup-${step}`} className="my-4">
    <Alert showIcon type="info" closable onClose={() => navigate(pathname + search, { replace: true })}
      message={`${t('guide.title')} · ${t(`guide.${step}`)}`}
      description={<>{t(`guide.${step}Hint`)}<div className="mt-2">
        <Button size="small" onClick={() => setTab('setup')}>{t('guide.recheck')}</Button>
      </div></>} />
  </div>
}
