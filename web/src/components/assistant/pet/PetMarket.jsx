import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Select, Space, Typography } from 'antd'
import { useTranslation } from 'react-i18next'
import api from '@/apis/fetch'
import { isMarketSheet, marketFile, petMarkets, searchMarket } from './petMarketClient'

const labels = {
  'zh-CN': {
    market: '选择市场', keyword: '输入关键词，留空浏览', search: '搜索', site: '打开官网', source: '查看来源',
    manual: '若在线操作失败，请在官网搜索并下载 ZIP，再通过本地导入添加。',
    previous: '上一页', next: '下一页', empty: '未找到匹配的形象', preview: '预览', loading: '正在加载预览…',
    previewError: '预览不可用', failed: '无法读取市场目录，请重试。', downloadError: '素材下载失败或格式不支持。',
    install: '导入', license: '素材许可', unknown: '未声明', rights: '仅导入你有权使用的素材。',
  },
  'zh-TW': {
    market: '選擇市場', keyword: '輸入關鍵字，留空瀏覽', search: '搜尋', site: '開啟官網', source: '檢視來源',
    manual: '若線上操作失敗，請在官網搜尋並下載 ZIP，再透過本機匯入新增。',
    previous: '上一頁', next: '下一頁', empty: '找不到符合的形象', preview: '預覽', loading: '正在載入預覽…',
    previewError: '預覽無法使用', failed: '無法讀取市場目錄，請重試。', downloadError: '素材下載失敗或格式不支援。',
    install: '匯入', license: '素材授權', unknown: '未聲明', rights: '僅匯入你有權使用的素材。',
  },
  en: {
    market: 'Choose market', keyword: 'Keyword (optional)', search: 'Search', site: 'Official site', source: 'View source',
    manual: 'If unavailable, search the official site, download a ZIP and use local import.',
    previous: 'Previous', next: 'Next', empty: 'No matching pets', preview: 'Preview', loading: 'Loading preview…',
    previewError: 'Preview unavailable', failed: 'Could not load catalog. Please retry.', downloadError: 'Download failed or unsupported format.',
    install: 'Import', license: 'Asset license', unknown: 'Not specified', rights: 'Only import assets you have permission to use.',
  },
}

// 按需读取一张预览，切换条目立即取消旧请求并释放临时地址。
function Preview({ market, item, tr }) {
  const [src, setSrc] = useState(null)
  const [sheet, setSheet] = useState(false)
  useEffect(() => {
    if (!item.preview) return
    const controller = new AbortController()
    let url
    marketFile(api, market, item.id, true, controller.signal).then(file => {
      if (controller.signal.aborted) return
      url = URL.createObjectURL(file)
      setSrc(url)
    }).catch(() => { if (!controller.signal.aborted) setSrc('') })
    return () => {
      controller.abort()
      if (url) URL.revokeObjectURL(url)
    }
  }, [market, item.id, item.preview])
  if (!src) return <Typography.Text type="secondary">{item.preview && src === null ? tr.loading : tr.previewError}</Typography.Text>
  return <div style={{ width: 120, height: 130, overflow: 'hidden' }}>
    <img alt={item.name} src={src} style={sheet ? { width: '800%', maxWidth: 'none' } : { width: '100%', height: '100%', objectFit: 'contain' }}
      onLoad={({ currentTarget: image }) => setSheet(market === 'petdex' && isMarketSheet(image.naturalWidth, image.naturalHeight))}
      onError={() => setSrc('')} />
  </div>
}

/** 挂载本身不访问市场。搜索、查看、导入均由用户显式触发，导入复用本地校验。 */
export default function PetMarket({ onInstall, busy }) {
  const { i18n } = useTranslation()
  const tr = labels[i18n.language] || labels['zh-CN']
  const [market, setMarket] = useState(petMarkets[0].value)
  const [keyword, setKeyword] = useState('')
  const [result, setResult] = useState(null)
  const [selected, setSelected] = useState(null)
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const request = useRef(null)
  const locked = busy || pending === 'download'
  const home = petMarkets.find(entry => entry.value === market).home
  useEffect(() => () => request.current?.abort(), [])

  const reset = () => {
    request.current?.abort()
    setResult(null)
    setSelected(null)
    setPending('')
    setError('')
  }
  const search = async (page = 1) => {
    if (locked) return
    reset()
    const controller = new AbortController()
    request.current = controller
    setPending('search')
    try {
      const data = await searchMarket(api, market, keyword, page, controller.signal)
      if (!controller.signal.aborted) setResult({ ...data, page })
    } catch {
      if (!controller.signal.aborted) setError('failed')
    } finally {
      if (!controller.signal.aborted) setPending('')
    }
  }
  const install = async () => {
    const controller = new AbortController()
    request.current = controller
    setPending('download')
    setError('')
    try {
      const file = await marketFile(api, market, selected.id, false, controller.signal)
      if (!controller.signal.aborted) await onInstall(file)
    } catch {
      if (!controller.signal.aborted) setError('downloadError')
    } finally {
      if (!controller.signal.aborted) setPending('')
    }
  }

  return <Space direction="vertical" style={{ width: '100%', overflowWrap: 'anywhere' }}>
    <Space wrap>
      <Select aria-label={tr.market} value={market} options={petMarkets} disabled={locked} style={{ width: 140 }}
        onChange={value => { reset(); setMarket(value) }} />
      <a href={home} target="_blank" rel="noopener noreferrer">{tr.site} ↗</a>
    </Space>
    <Space.Compact style={{ width: '100%' }}>
      <Input allowClear maxLength={100} disabled={locked} value={keyword} placeholder={tr.keyword} aria-label={tr.keyword}
        onChange={event => { reset(); setKeyword(event.target.value) }} onPressEnter={() => search()} />
      <Button disabled={locked} loading={pending === 'search'} onClick={() => search()}>{tr.search}</Button>
    </Space.Compact>
    <Typography.Text type="secondary">{tr.manual}</Typography.Text>
    {error && <Alert type="warning" message={tr[error]} />}
    {result && <>
      {!result.items.length && <div role="status">{tr.empty}</div>}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 150px), 1fr))', gap: 6 }}>
        {result.items.map(item => <Button key={item.id} disabled={locked} aria-pressed={selected === item}
          type={selected === item ? 'primary' : 'default'} style={{ whiteSpace: 'normal', height: 'auto', minWidth: 0 }}
          onClick={() => { setError(''); setSelected(item) }}>{tr.preview} · {item.name}</Button>)}
      </div>
      <Space wrap>
        <Button size="small" disabled={locked || result.page <= 1} onClick={() => search(result.page - 1)}>{tr.previous}</Button>
        {result.page}
        <Button size="small" disabled={locked || !result.hasMore} onClick={() => search(result.page + 1)}>{tr.next}</Button>
      </Space>
    </>}
    {selected && <div>
      <Preview key={selected.id} market={market} item={selected} tr={tr} />
      <div><strong>{selected.name}</strong>{selected.author && ` · ${selected.author}`}</div>
      {selected.description && <div>{selected.description}</div>}
      <div>{tr.license}: {selected.license || tr.unknown} · <a href={selected.source} target="_blank" rel="noopener noreferrer">{tr.source} ↗</a></div>
      <Space wrap><Typography.Text type="secondary">{tr.rights}</Typography.Text>
        <Button type="primary" loading={pending === 'download'} disabled={busy} onClick={install}>{tr.install}</Button>
      </Space>
    </div>}
  </Space>
}
