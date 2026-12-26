import { Tabs } from 'antd'
import { Navigate } from 'react-router-dom'
import { Proxy } from './components/Proxy'
import { Parameters } from './components/Parameters'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Recognition } from './components/Recognition'
import { Notification } from './components/Notification'
import Security from './components/Security'
import { RustAcceleration } from './components/RustAcceleration'
import { MobileTabs } from '@/components/MobileTabs'
import { useAtomValue } from 'jotai'
import { isMobileAtom } from '../../../store'
import { useTranslation } from 'react-i18next'

export const Setting = () => {
  const { t } = useTranslation()
  const [searchParams] = useSearchParams()
  const key = searchParams.get('key') || 'parameters'
  const navigate = useNavigate()
  const isMobile = useAtomValue(isMobileAtom)

  // Webhook 配置已迁到「媒体服务联动」，旧链接自动跳转
  if (key === 'webhook') {
    return <Navigate to="/media-fetch?key=webhook" replace />
  }
  // AI 已拆为独立一级页面，旧链接 /setting?key=automatch 自动跳转（保留锚点）
  if (key === 'automatch') {
    return <Navigate to={`/ai${window.location.hash || ''}`} replace />
  }

  const tabItems = [
    { label: t('settingPage.parameters'), key: 'parameters', children: <Parameters /> },
    { label: t('settingPage.proxy'), key: 'proxy', children: <Proxy /> },
    { label: t('settingPage.notification'), key: 'notification', children: <Notification /> },
    { label: t('settingPage.recognition'), key: 'recognition', children: <Recognition /> },
    // 离开时销毁统计快照，重新进入时读取最新的进程数据。
    { label: t('settingPage.rust'), key: 'rust', children: <RustAcceleration />, destroyOnHidden: true },
    { label: t('settingPage.security'), key: 'security', children: <Security /> },
  ]

  const handleTabChange = (newKey) => {
    navigate(`/setting?key=${newKey}`, {
      replace: true,
    })
  }

  return (
    <div className="my-6">
      {isMobile ? (
        <MobileTabs
          className="page-tabs"
          items={tabItems}
          defaultActiveKey={key}
          onChange={handleTabChange}
        />
      ) : (
        <Tabs
          className="page-tabs"
          activeKey={key}
          items={tabItems}
          onChange={handleTabChange}
        />
      )}
    </div>
  )
}
