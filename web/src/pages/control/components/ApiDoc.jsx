import { Button, Card } from 'antd'
import { useTranslation } from 'react-i18next'

// 在用户点击时同步请求独立窗口；仅用 _blank 通常会打开标签页。
const openDocs = () => {
  const width = Math.min(1280, Math.floor(window.screen.availWidth * 0.9))
  const height = Math.min(960, Math.floor(window.screen.availHeight * 0.9))
  window.open('/api/control/docs', '_blank', `popup=yes,noopener,noreferrer,width=${width},height=${height}`)
}

export const ApiDoc = () => {
  const { t } = useTranslation()
  return (
    <div className="my-6">
      <Card
        title={t('control.apiDocTitle')}
        extra={
          <Button onClick={openDocs}>
            {t('control.apiDocLink')}
          </Button>
        }
      >
        {/* 正文与独立窗口使用同一份交互文档，不再重复展示静态示例。 */}
        <iframe
          title={t('control.apiDocTitle')}
          className="w-full"
          style={{ height: 'max(420px, calc(100vh - 300px))', border: 0, backgroundColor: '#fff9fb' }}
          src="/api/control/docs"
        />
      </Card>
    </div>
  )
}
