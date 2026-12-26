import { Button, Card } from 'antd'
import { useTranslation } from 'react-i18next'
import { DomainExamples, SearchExamples } from './DomainExamples'

export const ApiDoc = () => {
  const { t } = useTranslation()
  return (
    <div className="my-6">
      <Card
        title={t('control.apiDocTitle')}
        extra={
          <Button
            onClick={() => {
              window.open('/api/control/docs', '_blank', 'noopener,noreferrer')
            }}
          >
            {t('control.apiDocLink')}
          </Button>
        }
      >
        <SearchExamples />
        <DomainExamples />
        <div className="w-full mt-4">
          <iframe
            title={t('control.apiDocTitle')}
            loading="lazy"
            className="w-full"
            style={{
              height: `calc(100vh - 300px)`,
              backgroundColor: '#fff9fb',
            }}
            src="/api/control/docs"
          ></iframe>
        </div>
      </Card>
    </div>
  )
}
