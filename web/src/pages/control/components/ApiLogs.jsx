import { Card, Empty, Input, Table, Tag, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { getControlApiKeyLog } from '../../../apis'
import dayjs from 'dayjs'
import { useAtomValue } from 'jotai'
import { isMobileAtom } from '../../../../store'
import { useTranslation } from 'react-i18next'

// 审计页只展示摘要，不展开历史请求头、请求体或响应原文。
export const ApiLogs = () => {
  const { t } = useTranslation()
  const [loading, setLoading] = useState(true)
  const [records, setRecords] = useState([])
  const [query, setQuery] = useState('')
  const filter = query.trim().toLowerCase()
  const logs = records.filter(record =>
    [record.endpoint, record.message, record.statusCode].some(value => String(value ?? '').toLowerCase().includes(filter))
  )
  const isMobile = useAtomValue(isMobileAtom)

  useEffect(() => {
    setLoading(true)
    getControlApiKeyLog()
      .then(res => {
        setRecords(res.data ?? [])
      })
      .finally(() => {
        setLoading(false)
      })
  }, [])

  const columns = [
    {
      title: t('control.apiLogsColumnTime'),
      dataIndex: 'accessTime',
      key: 'accessTime',
      width: 200,
      render: (_, record) => {
        return (
          <div>{dayjs(record.accessTime).format('YYYY-MM-DD HH:mm:ss')}</div>
        )
      },
    },
    {
      title: t('control.apiLogsColumnIp'),
      dataIndex: 'ipAddress',
      key: 'ipAddress',
      width: 150,
    },
    {
      title: t('control.apiLogsColumnEndpoint'),
      dataIndex: 'endpoint',
      key: 'endpoint',
      width: 200,
    },
    {
      title: t('control.apiLogsColumnStatusCode'),
      width: 200,
      dataIndex: 'statusCode',
      key: 'statusCode',
      render: (_, record) => {
        return (
          <Tag color={record.statusCode >= 400 ? 'red' : 'green'}>
            {record.statusCode}
          </Tag>
        )
      },
    },
    {
      title: t('control.apiLogsColumnMessage'),
      dataIndex: 'message',
      key: 'message',
      width: 400,
    },
  ]

  return (
    <div className="my-6">
      <Card title={t('control.apiLogsCardTitle')} loading={loading}>
        <div className="mb-4">{t('control.apiLogsDesc')}</div>
        <Input allowClear className="mb-4" value={query} onChange={event => setQuery(event.target.value)}
          placeholder={t('common.searchPlaceholder')} aria-label={t('control.apiLogsDesc')} />
        {logs.length === 0 && !loading ? (
          <Empty description={t('control.apiLogsNoRecords')} />
        ) : isMobile ? (
          <div className="space-y-4">
            {logs.map((log, index) => {
              const isSuccess = log.statusCode < 400;
              return (
                <Card
                  key={index}
                  size="small"
                  className="hover:shadow-lg transition-shadow duration-300"
                  bodyStyle={{ padding: '12px' }}
                >
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <div className={`w-2 h-2 rounded-full ${isSuccess ? 'bg-green-500' : 'bg-red-500'}`} />
                        <span className="text-sm font-medium">
                          {dayjs(log.accessTime).format('MM-DD HH:mm:ss')}
                        </span>
                      </div>
                      <Tag color={isSuccess ? 'success' : 'error'}>
                        {log.statusCode}
                      </Tag>
                    </div>
                    <div className="space-y-2">
                      <div className="flex items-center gap-3">
                        <span className="text-xs font-medium text-gray-500 dark:text-gray-400 w-8 shrink-0">IP:</span>
                        <Typography.Text code className="text-sm font-mono">
                          {log.ipAddress}
                        </Typography.Text>
                      </div>
                      <div className="flex items-start gap-3">
                        <span className="text-xs font-medium text-gray-500 dark:text-gray-400 w-8 shrink-0 mt-1">{t('control.apiLogsEndpoint')}:</span>
                        <Typography.Text code className="text-xs break-all flex-1">
                          {log.endpoint}
                        </Typography.Text>
                      </div>
                      {log.message && (
                        <div className="flex items-start gap-3">
                          <span className="text-xs font-medium text-gray-500 dark:text-gray-400 w-8 shrink-0 mt-1">{t('control.apiLogsMessage')}:</span>
                          <Typography.Text code className="text-xs break-all flex-1">
                            {log.message}
                          </Typography.Text>
                        </div>
                      )}
                    </div>
                  </div>
                </Card>
              );
            })}
          </div>
        ) : (
          <Table
            pagination={false}
            size="small"
            dataSource={logs}
            columns={columns}
            rowKey={(_, index) => index}
            scroll={{
              x: '100%',
              y: 600,
            }}
          />
        )}
      </Card>
    </div>
  )
}
