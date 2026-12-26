import { Collapse, Typography } from 'antd'
import { useTranslation } from 'react-i18next'

// 仅展示静态示例，不代用户执行外查或写请求；实际可用操作以授权目录为准。
const searchMedia = ['search', 'media', { keyword: '葬送的芙莉莲', season: 1 }]
const taskDetail = ['task', 'detail', { taskId: 'example-task' }]
const examples = [
  ['catalog', 'describe', { domain: 'task', action: 'detail' }],
  ['library', 'detail', { animeId: 123 }],
  searchMedia,
  ['danmaku', 'get', { episodeId: 12345 }],
  taskDetail,
  ['scheduler', 'list', {}],
  ['scraper', 'list', {}],
  ['system', 'rateLimitStatus', { stream: false }],
  ['diagnostic', 'downloadSegments', { taskId: 'example-task' }],
]

// 选源与选集共用同一搜索会话，两个导入动作互斥。
const selected = { searchId: 'example-search', resultIndex: 0 }
const flows = [
  ['manual', [searchMedia, ['danmaku', 'directImport', selected]]],
  ['episodes', [searchMedia, ['search', 'episodes', selected], ['danmaku', 'editedImport', {
    ...selected, episodes: [{ provider: 'bilibili', episodeId: 'example-episode', title: '第1集', episodeIndex: 1 }],
  }]]],
  ['auto', [['danmaku', 'autoImport', { searchType: 'keyword', searchTerm: '葬送的芙莉莲', mediaType: 'tv_series', season: 1, episode: '1-3' }]]],
]

/** 搜索和导入仅限 HTTP，示例只供复制，不自动发起请求。 */
export function SearchExamples() {
  const { t } = useTranslation()
  return <>
    <Typography.Paragraph>{t('control.searchGuide')}</Typography.Paragraph>
    <Collapse className="mb-4" size="small" defaultActiveKey={['manual']} items={flows.map(([key, steps]) => ({
      key, label: t(`control.flow_${key}`),
      children: [...steps, taskDetail].map(([domain, action, args], index) => (
        <div className="mb-2 break-all" key={action}>
          <div>{index + 1}. POST /api/control/{domain} · <strong>{action}</strong></div>
          <Typography.Text code copyable>{JSON.stringify({ action, arguments: args })}</Typography.Text>
        </div>
      )),
    }))} />
  </>
}

/** HTTP 与 MCP 共享同一份请求示例，避免嵌套两层 arguments。 */
export function DomainExamples({ mcp = false }) {
  const { t } = useTranslation()
  return (
    <>
      <Typography.Paragraph>{t('control.domainRequest')}</Typography.Paragraph>
      <Collapse size="small" defaultActiveKey={mcp ? ['catalog'] : []} items={examples.filter(([domain]) => !mcp || domain !== 'search').map(([domain, action, args]) => {
        const tool = domain === 'catalog' ? 'operation_catalog' : `${domain}_operation`
        const endpoint = `POST /api/control/${domain}`
        return {
          key: domain,
          label: <span className="break-all">{t(`control.domains.${domain}`)} · <code>{mcp ? tool : endpoint}</code></span>,
          children: (
            <div className="break-all">
              {mcp && <Typography.Text type="secondary">{endpoint}</Typography.Text>}
              <div><Typography.Text code copyable>{JSON.stringify({ action, arguments: args })}</Typography.Text></div>
            </div>
          ),
        }
      })} />
      <div className="mt-3"><Typography.Text type="secondary">{t('control.domainResponse')}</Typography.Text></div>
    </>
  )
}
