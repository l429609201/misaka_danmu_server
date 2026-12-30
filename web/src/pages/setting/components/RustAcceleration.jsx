import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Card, Switch, Tag, Typography } from 'antd'
import { SyncOutlined } from '@ant-design/icons'
import { getNativeStatus, setConfig } from '@/apis'
import { useMessage } from '@/MessageContext'

const { Text } = Typography

// 仅用于分类和排序，实际展示项由后端能力及统计决定。
const operationGroups = {
  payload: ['decompress', 'decode_json', 'parse_danmaku_xml', 'extract_json', 'extract_xml', 'extract_html',
    'extract_embedded_json', 'extract_protobuf', 'convert_danmaku'],
  search: ['normalize_search_titles', 'candidate_masks', 'fallback_match_scores', 'episode_mappings'],
  filenames: ['parse_filename', 'extract_season_episode_batch'],
  data: ['parse_xml', 'generate_xml', 'normalize_batch', 'density'],
  merge: ['merge_order', 'merge_sources', 'adjust_times', 'playback_timing'],
  playback: ['playback_pipeline', 'sample_indices', 'filter_literals', 'filter_regex', 'repeat_indices', 'format_output'],
}
const knownOperations = new Set(Object.values(operationGroups).flat())

/** 来源与组合覆盖均不计入额外命中；外部库没有 Rust 决策。 */
const OperationStats = ({ stats, external = false }) => {
  const { t } = useTranslation()
  const providers = Object.entries(stats.providers ?? {}).sort((a, b) => b[1] - a[1])
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-1 text-sm tabular-nums mt-1" style={{ color: 'var(--color-text-secondary)' }}>
      {(external ? ['calls', 'errors'] : ['calls', 'hits', 'fallbacks', 'errors', 'skipped']).map(key => (
        <span key={key}>{t(`rust.${key}`)} {stats[key]}</span>
      ))}
      {Object.entries(stats.engineHits ?? {}).map(([engine, count]) => (
        <Tag color="green" key={engine}>{t('rust.engineHits')} · {engine}: {count}</Tag>
      ))}
      {Object.entries(stats.coveredBy ?? {}).map(([parent, count]) => (
        <Tag color="blue" key={parent} className="!whitespace-normal break-all">
          {t('rust.coveredBy')} · {t(`rust.operations.${parent}`, { defaultValue: parent })}: {count}
        </Tag>
      ))}
      {['prepareMs', 'nativeMs', 'finishMs', 'fullMs'].map(key => {
        const value = key === 'nativeMs' ? stats.totalMs : stats[key]
        return value != null && <span key={key}>{t(`diagnostics.${key}`)} {Number(value.toFixed(3))} ms</span>
      })}
      {Object.entries(stats.reasons ?? {}).filter(([reason]) => reason !== 'hit').map(([reason, count]) => (
        <Tag key={reason}>{t(`rust.reasons.${reason}`, { defaultValue: reason })}: {count}</Tag>
      ))}
      {providers.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 w-full">
          <span>{t('rust.providerCalls')}</span>
          {providers.map(([provider, count]) => (
            <Tag key={provider} className="!whitespace-normal break-all">{provider}: {count}</Tag>
          ))}
        </div>
      )}
    </div>
  )
}

/** 独立管理 Rust 加速配置与当前进程的统计，不触发版本或 Docker 检查。 */
export const RustAcceleration = () => {
  const { t } = useTranslation()
  const messageApi = useMessage()
  const [native, setNative] = useState(null)
  const [savingNative, setSavingNative] = useState(null)
  const [refreshingNative, setRefreshingNative] = useState(false)
  const nativeRequest = useRef(0)
  const refreshNative = useCallback(async () => {
    const id = ++nativeRequest.current
    setRefreshingNative(true)
    try {
      const { data } = await getNativeStatus()
      if (id === nativeRequest.current) setNative(data)
    } catch {
      if (id === nativeRequest.current) setNative(false)
    } finally {
      if (id === nativeRequest.current) setRefreshingNative(false)
    }
  }, [])
  useEffect(() => {
    refreshNative()
    return () => { nativeRequest.current++ }
  }, [refreshNative])
  const capabilities = new Set(native?.capabilities ?? [])
  // 未安装的能力也可能有回退统计；旧版服务没有 disabled 字段，只展示能力名称。
  const operations = new Set([...capabilities, ...Object.keys(native?.statistics ?? {})])
  const groups = Object.entries(operationGroups).map(([group, names]) => [group, names.filter(name => operations.has(name))])
  // 前后端版本不一致时，新能力仍可按原标识查看和配置。
  groups.push(['other', [...operations].filter(name => !knownOperations.has(name))])
  const nativeBusy = refreshingNative || savingNative !== null
  const toggleNative = async (checked, operation = null) => {
    if (nativeBusy) return
    setSavingNative(operation ?? true)
    try {
      if (operation === null) {
        await setConfig('rustAccelerationEnabled', String(checked))
      } else {
        // 全量写回禁用列表，保留当前扩展未提供的其他配置。
        const disabled = new Set(native.disabled)
        if (checked) disabled.delete(operation)
        else disabled.add(operation)
        await setConfig('rustDisabledOperations', JSON.stringify([...disabled]))
      }
    } catch {
      messageApi.error(t('rust.error'))
    } finally {
      await refreshNative()
      setSavingNative(null)
    }
  }

  return (
    <Card size="small">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <Text strong>{t('rust.title')}</Text>
        <div className="flex items-center gap-3">
          <Button icon={<SyncOutlined />} aria-label={t('rust.refresh')}
            loading={refreshingNative} disabled={nativeBusy} onClick={refreshNative}>
            {t('common.refresh')}
          </Button>
          <Switch aria-label={t('rust.title')} checked={!!native?.configured}
            loading={savingNative === true} disabled={nativeBusy || !native || (!native.available && !native.configured)}
            onChange={checked => toggleNative(checked)} />
        </div>
      </div>
      {native === false ? (
        <Button type="link" className="!h-auto !whitespace-normal" disabled={nativeBusy} onClick={refreshNative}>
          {t('rust.retry')}
        </Button>
      ) : native && (
        <div className="mt-2 break-words">
          <Tag color={native.enabled ? 'green' : 'default'}>{t(native.enabled ? 'rust.active' : 'rust.inactive')}</Tag>
          <Text type="secondary">{native.available ? `v${native.version} · API ${native.api_version}` : t('rust.missing')}</Text>
          {native.architecture && <Text type="secondary"> · {native.architecture}</Text>}
          {native.externalDecoders && (
            <section className="mt-5">
              <Text strong>{t('rust.external')}</Text>
              <div><Text type="secondary">{t('rust.externalHint')}</Text></div>
              {Object.entries(native.externalDecoders).map(([engine, stats]) => (
                <div key={engine} className="py-2 border-b" style={{ borderColor: 'var(--color-border)' }}>
                  <Text>{engine}</Text>
                  <OperationStats stats={stats} external />
                </div>
              ))}
            </section>
          )}
          {operations.size > 0 && (
            <section className="mt-5">
              <div><Text strong>{t('rust.features')} ({capabilities.size}/{operations.size})</Text></div>
              {native.statistics && <Text type="secondary">{t('rust.statsHint')}</Text>}
              {groups.map(([group, names]) => names.length > 0 && (
                <section key={group} className="mt-5">
                  <h3 className="font-semibold text-base">{t(`rust.groups.${group}`)}</h3>
                  {names.map(name => {
                    const stats = native.statistics?.[name]
                    const label = group === 'other' ? name : t(`rust.operations.${name}`)
                    return (
                      <div key={name} className="py-2 border-b" style={{ borderColor: 'var(--color-border)' }}>
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex flex-wrap items-baseline gap-x-2 min-w-0">
                            {label !== name && <Text>{label}</Text>}
                            <code className="break-all text-xs">{name}</code>
                          </div>
                          {!capabilities.has(name) ? <Tag>{t('rust.unavailable')}</Tag> : Array.isArray(native.disabled) && (
                            <Switch className="shrink-0" aria-label={label} checked={!native.disabled.includes(name)}
                              loading={savingNative === name} disabled={nativeBusy || !native.configured}
                              onChange={checked => toggleNative(checked, name)} />
                          )}
                        </div>
                        {stats && <OperationStats stats={stats} />}
                      </div>
                    )
                  })}
                </section>
              ))}
            </section>
          )}
        </div>
      )}
    </Card>
  )
}
