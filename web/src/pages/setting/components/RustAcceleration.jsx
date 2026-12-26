import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Card, Switch, Tag, Typography } from 'antd'
import { SyncOutlined } from '@ant-design/icons'
import { getNativeStatus, setConfig } from '@/apis'
import { useMessage } from '@/MessageContext'

const { Text } = Typography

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
  const capabilities = native?.capabilities ?? []
  // 未安装的能力也可能有回退统计；旧版服务没有 disabled 字段，只展示能力名称。
  const operations = [...new Set([...capabilities, ...Object.keys(native?.statistics ?? {})])]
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
          <Tag color={native.enabled ? 'green' : 'default'}>{native.enabled ? 'Rust' : 'Python'}</Tag>
          <Text type="secondary">{native.available ? `v${native.version} · API ${native.api_version}` : t('rust.missing')}</Text>
          {native.architecture && <Text type="secondary"> · {native.architecture}</Text>}
          {operations.length > 0 && (
            <section className="mt-5">
              <div><Text strong>{t('rust.features')} ({capabilities.length}/{operations.length})</Text></div>
              {native.statistics && <Text type="secondary">{t('rust.statsHint')}</Text>}
              {operations.map(name => {
                const stats = native.statistics?.[name]
                return (
                  <div key={name} className="py-2 border-b" style={{ borderColor: 'var(--color-border)' }}>
                    <div className="flex items-center justify-between gap-2">
                      <code className="min-w-0 break-all">{name}</code>
                      {!capabilities.includes(name) ? <Tag>{t('rust.unavailable')}</Tag> : Array.isArray(native.disabled) && (
                        <Switch className="shrink-0" aria-label={name} checked={!native.disabled.includes(name)}
                          loading={savingNative === name} disabled={nativeBusy || !native.configured}
                          onChange={checked => toggleNative(checked, name)} />
                      )}
                    </div>
                    {stats && (
                      <div className="flex flex-wrap gap-x-3 text-sm tabular-nums mt-1" style={{ color: 'var(--color-text-secondary)' }}>
                        <span>{t('rust.calls')} {stats.calls}</span>
                        <span>{t('rust.hits')} {stats.hits}</span>
                        <span>{t('rust.fallbacks')} {stats.fallbacks}</span>
                        <span>{t('rust.errors')} {stats.errors}</span>
                        <span>{t('rust.skipped')} {stats.skipped}</span>
                        <span>{t('rust.time')} {stats.totalMs} ms</span>
                        <span>{t(['parse_xml', 'parse_ezdmw_xml'].includes(name) ? 'rust.minChars' : 'rust.minSize')} {stats.minSize}</span>
                      </div>
                    )}
                  </div>
                )
              })}
            </section>
          )}
        </div>
      )}
    </Card>
  )
}
