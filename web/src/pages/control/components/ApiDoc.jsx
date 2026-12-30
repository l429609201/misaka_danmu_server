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
            href="/api/control/docs"
            target="_blank"
            rel="noopener noreferrer"
          >
            {t('control.apiDocLink')}
          </Button>
        }
      >
        <SearchExamples />
        <DomainExamples />
      </Card>
    </div>
  )
}
