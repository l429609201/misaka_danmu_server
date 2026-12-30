import { Alert, Button, Card, Drawer, Empty, Spin, Tabs, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { getTaskDiagnostic } from '@/apis'

const actions = ['taskPerformance', 'downloadSegments', 'fallbackTrace', 'rustStatistics', 'notificationHistory']
// 只呈现可解释的诊断字段，禁止把响应对象整体渲染为原始日志。
const fields = [
  'kind', 'stepName', 'provider', 'episodeId', 'queueMs', 'runMs', 'outcome', 'success',
  'durationMs', 'quotaWaitMs', 'quotaOutcome', 'segmentLimit', 'peakSegments', 'peakHttp',
  'scheduled', 'completed', 'earlyStopReason', 'requestCount', 'retryCount', 'networkWallMs',
  'intervalWaitMs', 'decodeMs', 'parseMs', 'mergeMs', 'xmlMs', 'fileMs', 'dbMs', 'writtenCount',
  'addedCount', 'lookupKind', 'cacheLayer', 'hit', 'joined', 'joinedTaskId', 'triggerReason',
  'operation', 'decision', 'reason', 'prepareMs', 'nativeMs', 'finishMs', 'fullMs', 'adapterMs', 'calls', 'hits', 'fallbacks',
  'skipped', 'errors', 'usageRate', 'hitRate', 'event', 'scope', 'template', 'sendOutcome',
  'skipReason', 'startedAt', 'endedAt', 'traceId', 'parentTaskId', 'attemptId', 'taskId',
]

function MetricRow({ record, taskId }) {
  const { t } = useTranslation()
  const format = (key, value) => {
    if (value == null) return t('common.noData')
    if (typeof value === 'boolean') return t(value ? 'common.yes' : 'common.no')
    if (key.endsWith('Ms')) return `${value} ms`
    if (key.endsWith('Rate')) return `${(value * 100).toFixed(1)}%`
    return value
  }
  const keys = fields.filter(key => Object.hasOwn(record, key) &&
    !(key === 'taskId' && record[key] === taskId) &&
    (record[key] == null || ['string', 'number', 'boolean'].includes(typeof record[key])))
  if (!keys.length) return null
  return (
    <Card size="small">
      <div className="flex flex-wrap gap-x-4 gap-y-1 break-all tabular-nums">
        {keys.map(key => (
          <div key={key}>
            <Typography.Text type="secondary">{t(`diagnostics.${key}`, { defaultValue: key })} </Typography.Text>
            <Typography.Text>{format(key, record[key])}</Typography.Text>
          </div>
        ))}
        {record.reasons && Object.entries(record.reasons).filter(([reason, count]) => reason !== 'hit' && typeof count === 'number').map(([reason, count]) => (
          <Typography.Text key={reason}>{t(`rust.reasons.${reason}`, { defaultValue: reason })}: {count}</Typography.Text>
        ))}
      </div>
    </Card>
  )
}

/** 每次仅查询所选诊断，切换任务或关闭抽屉立即取消。 */
function DiagnosticResult({ action, taskId }) {
  const { t } = useTranslation()
  const [result, setResult] = useState(null)
  const [cursor, setCursor] = useState(0)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setResult(null)
    getTaskDiagnostic(action, taskId, cursor, controller.signal)
      .then(({ data }) => { if (!controller.signal.aborted) setResult(data) })
      .catch(error => { if (!controller.signal.aborted) setResult({ code: error.code, missing: error.missing }) })
    return () => controller.abort()
  }, [action, taskId, cursor, revision])

  if (!result) return <Spin />
  const { code, data, missing, nextCursor } = result
  const issues = missing?.map(({ field, reason, message }, index) => (
    <div key={index}>{field && `${field}: `}{message} ({reason})</div>
  ))
  // 服务端根据登录身份判定管理员，不能用前端用户名推断权限。
  if (code === 403) return <Alert showIcon type="warning" message={t('diagnostics.forbidden')} />
  const rows = Array.isArray(data) ? data : data ? [data, ...(data.items ?? []), ...(data.steps ?? [])] : []
  return (
    <div className="space-y-3">
      {code !== 200 ? (
        <Alert type="error" showIcon message={`${code ?? ''} ${t('diagnostics.failed')}`} description={issues} />
      ) : (
        <>
          {!!issues?.length && <Alert type="warning" showIcon message={issues} />}
          {!rows.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('common.noData')} />}
          {rows.map((record, index) => <MetricRow key={index} record={record} taskId={taskId} />)}
          {!!data?.children?.length && <Typography.Text strong>{t('diagnostics.children')}</Typography.Text>}
          {data?.children?.map((record, index) => <MetricRow key={index} record={record} taskId={taskId} />)}
        </>
      )}
      <div className="flex gap-2">
        <Button onClick={() => { setCursor(0); setRevision(value => value + 1) }}>{t('common.refresh')}</Button>
        {code === 200 && Number.isInteger(nextCursor) && nextCursor > cursor && (
          <Button onClick={() => setCursor(nextCursor)}>{t('common.nextPage')}</Button>
        )}
      </div>
    </div>
  )
}

/** 单任务只读详情，不展示进程累计统计。 */
export function TaskDiagnostics({ taskId, onClose }) {
  const { t } = useTranslation()
  const [action, setAction] = useState(actions[0])
  return (
    <Drawer open width="min(640px, 100vw)" title={t('diagnostics.title')} onClose={onClose}>
      <Typography.Paragraph copyable className="break-all">{taskId}</Typography.Paragraph>
      <Typography.Text type="secondary">{t('diagnostics.hint')}</Typography.Text>
      <Tabs activeKey={action} onChange={setAction} items={actions.map(key => ({ key, label: t(`diagnostics.${key}`) }))} />
      <DiagnosticResult key={`${taskId}:${action}`} taskId={taskId} action={action} />
    </Drawer>
  )
}
