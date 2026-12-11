import { useEffect, useState } from 'react'
import { Alert, Button, Card, Form, Input, InputNumber, Select, Space, Spin } from 'antd'
import { useTranslation } from 'react-i18next'
import { getConfig, setConfig } from '../../../apis'
import { useMessage } from '../../../MessageContext'
import { normalizeTimingRule, parseTimingRules, timingRulesKey, validScaleDuration } from './timingRules.js'

/** 编辑输出校时规则，不修改弹幕库中的单集数据。 */
export function TimingRules() {
  const { t } = useTranslation()
  const label = key => t(`bullet.timing.${key}`)
  const message = useMessage()
  const [form] = Form.useForm()
  const [status, setStatus] = useState('loading')
  const [attempt, setAttempt] = useState(0)
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    let active = true
    setStatus('loading')
    getConfig(timingRulesKey).then(({ data }) => {
      if (!active) return
      form.setFieldsValue({ rules: parseTimingRules(data.value) })
      setStatus('ready')
    }).catch(() => { if (active) setStatus('error') })
    return () => { active = false }
  }, [form, attempt])

  const save = async ({ rules }) => {
    setSaving(true)
    try {
      await setConfig(timingRulesKey, JSON.stringify(rules.map(rule => normalizeTimingRule(rule))))
      message.success(t('common.save_success'))
    } catch {
      message.error(t('common.save_failed'))
    } finally {
      setSaving(false)
    }
  }

  if (status === 'error') return <Alert type="error" showIcon message={label('loadError')} action={<Button onClick={() => setAttempt(n => n + 1)}>{t('common.retry')}</Button>} />
  if (status === 'loading') return <Spin />
  return (
    <Form form={form} layout="vertical" disabled={saving} onFinish={save}>
      <Alert className="mb-4" type="info" showIcon message={label('hint')} />
      <Form.List name="rules">
        {(fields, { add, remove }) => <>
          {fields.map(({ key, name }) => (
            <Card key={key} size="small" className="mb-4" title={label('rule') + ' ' + (name + 1)} extra={<Button type="link" danger onClick={() => remove(name)}>{t('common.delete')}</Button>}>
              <Space wrap align="start">
                <Form.Item label={label('title')} name={[name, 'title']} rules={[{ required: true, whitespace: true, message: t('common.required') }]}><Input /></Form.Item>
                {['season', 'episode'].map(field => <Form.Item key={field} label={label(field)} name={[name, field]} rules={[{ type: 'integer', min: 0, max: Number.MAX_SAFE_INTEGER, message: label('integer') }]}><InputNumber min={0} /></Form.Item>)}
                <Form.Item label={label('source')} name={[name, 'source']}><Input placeholder={label('sourceExample')} /></Form.Item>
              </Space>
              <div><Space wrap align="start">
                <Form.Item label={label('mode')} name={[name, 'mode']}><Select style={{ minWidth: 140 }} options={['fixed', 'scale'].map(value => ({ value, label: label(value) }))} /></Form.Item>
                <Form.Item noStyle shouldUpdate>{() => {
                  const scaling = form.getFieldValue(['rules', name, 'mode']) === 'scale'
                  return <>
                    <Form.Item label={label(scaling ? 'endOffset' : 'offset')} name={[name, 'offsetSeconds']} rules={[{ required: true, type: 'number', message: t('common.required') }]}><InputNumber step={0.1} /></Form.Item>
                    {scaling && <Form.Item label={label('duration')} name={[name, 'sourceDurationSeconds']} extra={label('durationHint')}
                      dependencies={[['rules', name, 'offsetSeconds']]} rules={[{ required: true, message: t('common.required') }, { validator: (_, v) => {
                        const offset = form.getFieldValue(['rules', name, 'offsetSeconds']) ?? 0
                        return v == null || validScaleDuration(v, offset) ? Promise.resolve() : Promise.reject(new Error(label('positive')))
                      } }]}><InputNumber min={0} /></Form.Item>}
                  </>
                }}</Form.Item>
              </Space></div>
            </Card>
          ))}
          <Space wrap>
            <Button onClick={() => add({ mode: 'fixed' })}>{label('add')}</Button>
            <Button type="primary" htmlType="submit" loading={saving}>{t('common.save')}</Button>
          </Space>
        </>}
      </Form.List>
    </Form>
  )
}
