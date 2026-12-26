import { Collapse, Typography } from 'antd'
import { useTranslation } from 'react-i18next'

// 仅展示静态示例，不代用户执行外查或写请求；实际可用操作以授权目录为准。
const examples = [
  ['catalog', 'describe', { domain: 'task', action: 'detail' }],
  ['library', 'detail', { animeId: 123 }],
  ['search', 'episodes', { searchId: 'example-search', resultIndex: 0 }],
  ['danmaku', 'refresh', { episodeId: 12345 }],
  ['task', 'detail', { taskId: 'example-task' }],
  ['scheduler', 'list', {}],
  ['scraper', 'list', {}],
  ['system', 'rateLimitStatus', { stream: false }],
  ['diagnostic', 'downloadSegments', { taskId: 'example-task' }],
]

/** HTTP 与 MCP 共享同一份请求示例，避免嵌套两层 arguments。 */
export function DomainExamples({ mcp = false }) {
  const { t } = useTranslation()
  return (
    <>
      <Typography.Paragraph>{t('control.domainRequest')}</Typography.Paragraph>
      <Collapse size="small" defaultActiveKey={['catalog']} items={examples.filter(([domain]) => !mcp || domain !== 'search').map(([domain, exampleAction, args]) => {
        // MCP 只能获取弹幕摘要，不提供刷新任务。
        const action = mcp && domain === 'danmaku' ? 'get' : exampleAction
        const tool = domain === 'catalog' ? 'operation_catalog' : `${domain}_operation`
        const endpoint = `POST /api/control/${domain}`
        return {
          key: domain,
          label: <span className="break-all">{t(`control.domains.${domain}`)} · <code>{mcp ? tool : endpoint}</code></span>,
          children: (
            <div className="break-all">
              <Typography.Text type="secondary">{mcp ? endpoint : tool}</Typography.Text>
              <div><Typography.Text code copyable>{JSON.stringify({ action, arguments: args })}</Typography.Text></div>
            </div>
          ),
        }
      })} />
      <div className="mt-3"><Typography.Text type="secondary">{t('control.domainResponse')}</Typography.Text></div>
    </>
  )
}
