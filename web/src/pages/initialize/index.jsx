import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Checkbox, Divider, Form, Input, InputNumber, Select, Space, Spin, Typography } from 'antd'
import { MoonOutlined, SunOutlined } from '@ant-design/icons'
import { useTranslation } from 'react-i18next'
import { useThemeMode } from '@/ThemeProvider'
import { SUPPORTED_LANGUAGES } from '@/i18n'
import { retryStartup, setupRequest, startupHealth } from '@/apis/initialization'
import { RoutePaths } from '@/general/RoutePaths'

export function Initialize() {
  const { t } = useTranslation('translation', { keyPrefix: 'initialize' })
  const { language, setLanguage, isDark, toggleDarkMode } = useThemeMode()
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const [status, setStatus] = useState('starting')
  const [health, setHealth] = useState({})
  const [probeError, setProbeError] = useState(null)
  const [refresh, setRefresh] = useState(0)
  const [state, setState] = useState(null)
  const [busy, setBusy] = useState('')
  const [existing, setExisting] = useState(null)
  const [redisOK, setRedisOK] = useState(false)
  const code = useRef('')
  const saved = useRef(false)
  // 验证码通过后才挂载表单，显式同步初始值和用户后续选择。
  const [redis, setRedis] = useState(false)
  const [empty, setEmpty] = useState(false)
  const locked = key => state.locked.includes(key)
  const configured = key => state.configured.includes(key)

  useEffect(() => {
    let stopped = false, timer
    async function check() {
      const info = await startupHealth().catch(() => ({ status: 'offline' }))
      if (stopped) return
      setHealth(info)
      const result = info.status
      if (result === 'ok') return window.location.replace(RoutePaths.LOGIN)
      // 保存回调和业务启动之间可能短暂返回 setup，不重新展示验证码。
      setStatus(saved.current && result === 'setup' ? 'starting' : result)
      if (result !== 'setup' || saved.current) timer = setTimeout(check, 2500)
    }
    if (status !== 'setup') check()
    return () => { stopped = true; clearTimeout(timer) }
  }, [status, refresh])

  async function retry() {
    setBusy('retry')
    try { await retryStartup() }
    catch { message.warning(t('retryFailed')) }
    finally {
      setRefresh(n => n + 1)
      setBusy('')
    }
  }

  function failure(info) {
    return <Alert type="error" showIcon role="alert" className="my-3"
      message={`${t(`stage.${info.stage}`)}${info.code ? ` (${info.code})` : ''}`}
      description={t(`reason.${info.reason}`, { defaultValue: t('reason.unknown') })} />
  }

  function field(key, control = <Input />, disabled = false) {
    const readOnly = locked(key)
    const note = readOnly ? t('locked') : configured(key) ? t('keep') : ''
    return <Form.Item name={key.split('.')} label={t(key)} extra={note} preserve={false}
      rules={readOnly || disabled || configured(key) ? [] : [{ required: true, message: t('required') }]}>
      <control.type {...control.props} disabled={busy !== '' || readOnly || disabled} />
    </Form.Item>
  }

  // 仅传可编辑字段，已配置的密码留空表示保留原值。
  function payload(section) {
    const data = {}
    for (const [name, value] of Object.entries(form.getFieldValue(section) || {})) {
      const key = `${section}.${name}`
      if (locked(key) || (!value && configured(key)) || (name === 'redis_url' && !redis)) continue
      data[name] = value
    }
    if (section === 'database' && empty && !locked('database.password')) data.password = ''
    return data
  }

  async function run(action, values) {
    if (busy) return
    setBusy(action)
    try {
      if (action === 'state') {
        const token = values.code.trim()
        const result = await setupRequest(action, token)
        code.current = token
        setRedis(result.values.cache.backend === 'redis')
        setState(result)
      } else if (action === 'save') {
        if (existing === null || (redis && !redisOK)) return
        const body = { database: payload('database'), cache: payload('cache') }
        if (!existing) body.admin = payload('admin')
        await setupRequest(action, code.current, body)
        saved.current = true
        code.current = ''
        setState(null)
        setStatus('starting')
      } else {
        const section = action === 'database' ? 'database' : 'cache'
        if (section === 'database') { setExisting(null); setProbeError(null) }
        else setRedisOK(false)
        await form.validateFields([[section]], { recursive: true })
        const result = await setupRequest(action, code.current, { [section]: payload(section) })
        if (section === 'database') setExisting(result.has_users)
        else setRedisOK(true)
        message.success(t('connected'))
      }
    } catch (error) {
      if (error.diagnostic) {
        setExisting(null)
        setProbeError(error.diagnostic)
      } else if (!error.errorFields) message.error(error.message || t('offline'))
    } finally { setBusy('') }
  }

  const grid = 'grid grid-cols-1 sm:grid-cols-2 gap-x-4'
  const options = keys => keys.map(value => ({ value, label: t(value) }))
  const password = <Input.Password autoComplete="new-password" />
  return <main className="login-panel max-w-2xl mx-auto rounded-xl shadow-lg border border-gray-200 dark:border-white/10 p-5 sm:p-8 mb-12">
    <header className="flex items-center justify-between gap-2 flex-wrap">
      <Space><img width="36" src="/images/logo.png" alt="" /><Typography.Text strong>Misaka</Typography.Text></Space>
      <Space><Button aria-label={t('theme')} type="text" icon={isDark ? <SunOutlined /> : <MoonOutlined />} onClick={toggleDarkMode} />
        <Select value={language} onChange={setLanguage} options={SUPPORTED_LANGUAGES.map(l => ({ value: l.key, label: l.name }))} /></Space>
    </header>
    <Typography.Title level={3}>{t(status === 'database_unavailable' ? 'dbFailed' : saved.current ? 'saved' : 'title')}</Typography.Title>
    {status === 'database_unavailable' ? <>
      {health.diagnostic && failure(health.diagnostic)}
      <Typography.Paragraph>{t('manualHint')}</Typography.Paragraph>
      <Space wrap>
        <Button type="primary" loading={busy === 'retry' || health.checking} disabled={!health.canRetry} onClick={retry}>{t('retry')}</Button>
        <Typography.Text type="secondary" aria-live="polite">{t(health.checking ? 'checkingDB' : 'autoRetry')}</Typography.Text>
      </Space>
    </> : status !== 'setup' ? <Alert showIcon icon={<Spin size="small" />} message={t(status)} /> : !state ?
      <Form key="auth" layout="vertical" onFinish={values => run('state', values)} disabled={!!busy}>
        <Typography.Paragraph>{t('intro')}</Typography.Paragraph>
        <Form.Item name="code" label={t('code')} rules={[{ required: true, whitespace: true, message: t('required') }]}>
          <Input.Password autoComplete="one-time-code" />
        </Form.Item>
        <Button block type="primary" htmlType="submit" loading={!!busy}>{t('verify')}</Button>
      </Form> :
      <Form key="setup" form={form} layout="vertical" disabled={!!busy} scrollToFirstError
        initialValues={{ ...state.values, admin: { initial_user: state.values.admin?.initial_user || 'admin' } }}
        onValuesChange={change => {
          if (change.database || 'empty' in change) { setExisting(null); setProbeError(null) }
          if (change.database?.type && !locked('database.port')) form.setFieldValue(['database','port'], change.database.type === 'mysql' ? 3306 : 5432)
          if ('empty' in change) setEmpty(change.empty)
          if (change.cache?.backend) setRedis(change.cache.backend === 'redis')
          if (change.cache) setRedisOK(false)
        }} onFinish={() => run('save')}>
        <Divider orientation="left">01 · {t('db')}</Divider>
        <div className={grid}>
          {field('database.type', <Select options={options(['mysql','postgresql'])} />)}
          {field('database.name')}{field('database.host')}
          {field('database.port', <InputNumber min={1} max={65535} precision={0} style={{width:'100%'}} />)}
          {field('database.user')}{field('database.password', password, empty)}
        </div>
        {!locked('database.password') && <Form.Item name="empty" valuePropName="checked"><Checkbox>{t('empty')}</Checkbox></Form.Item>}
        <Space wrap><Button loading={busy === 'database'} onClick={() => run('database')}>{t('testDB')}</Button>
          {existing !== null && <Typography.Text type="success">{t('probeOK')}</Typography.Text>}</Space>
        {probeError && failure(probeError)}
        <Divider orientation="left">02 · {t('cacheTitle')}</Divider>
        {field('cache.backend', <Select options={options(['memory','databaseCache','hybrid','redis']).map(o => o.value === 'databaseCache' ? {...o,value:'database'} : o)} />)}
        {redis && <>{field('cache.redis_url', password)}<Space wrap><Button loading={busy === 'redis'} onClick={() => run('redis')}>{t('testRedis')}</Button>
          {redisOK && <Typography.Text type="success">{t('connected')}</Typography.Text>}</Space></>}
        <Divider orientation="left">03 · {t('account')}</Divider>
        {existing !== false ? <Alert type="info" showIcon message={t(existing ? 'keepUsers' : 'testFirst')} /> : <>
          {field('admin.initial_user')}
          <div className={grid}>{field('admin.initial_password', password)}
            {!locked('admin.initial_password') && <Form.Item name="confirm" preserve={false} label={t('confirm')} dependencies={[[ 'admin','initial_password' ]]}
              rules={[{validator: (_, value) => (value || '') === (form.getFieldValue(['admin','initial_password']) || '') ? Promise.resolve() : Promise.reject(Error(t('mismatch')))}]}>{password}</Form.Item>}
          </div></>}
        <Divider />
        <Typography.Paragraph type="secondary">{t('hint')}</Typography.Paragraph>
        <Button block size="large" type="primary" htmlType="submit" loading={busy === 'save'} disabled={!!busy || existing === null || (redis && !redisOK)}>{t('save')}</Button>
      </Form>}
  </main>
}
