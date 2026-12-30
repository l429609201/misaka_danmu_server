import { Tabs } from 'antd'
import { TokenManage } from './components/TokenManage'
import { SetupHint } from '@/pages/home/components/SetupGuide'
import { TimingRules } from './components/TimingRules.jsx'
import { OutputManage } from './components/OutputManage'
import { MatchFallbackSetting } from './components/MatchFallbackSetting'
import DanmakuStorage from '../setting/components/DanmakuStorage'
import { DataCheckPanel } from './components/DataCheckPanel'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { MobileTabs } from '@/components/MobileTabs'
import { useAtomValue } from 'jotai'
import { isMobileAtom } from '../../../store/index.js'
import { useTranslation } from 'react-i18next'

export const Bullet = () => {
  const { t } = useTranslation()
  const [searchParams] = useSearchParams()
  const key = searchParams.get('key') || 'token'
  const navigate = useNavigate()
  const isMobile = useAtomValue(isMobileAtom)

  const tabItems = [
    {
      label: t('bullet.tabToken'),
      key: 'token',
      children: <TokenManage />,
    },
    {
      label: t('bullet.tabOutput'),
      key: 'output',
      children: <OutputManage />,
    },
    {
      label: t('bullet.timing.tab'),
      key: 'timing',
      children: <TimingRules />,
    },
    {
      label: t('bullet.tabStorage'),
      key: 'storage',
      children: <DanmakuStorage />,
    },
    {
      label: t('bullet.tabFallback'),
      key: 'fallback',
      children: <><SetupHint step="fallback" /><MatchFallbackSetting /></>,
    },
    {
      label: t('bullet.tabDataCheck'),
      key: 'data-check',
      children: <DataCheckPanel />,
    },
  ]

  const handleTabChange = (newKey) => {
    navigate(`/bullet?key=${newKey}`, {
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
