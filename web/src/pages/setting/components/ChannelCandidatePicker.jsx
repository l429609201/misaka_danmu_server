import { useState } from 'react'
import { Button, Form, Select, Space } from 'antd'
import { useTranslation } from 'react-i18next'
import { getChannelActionCandidates } from '../../../apis'
import { getLocalizedField } from '../../../utils/i18nDynamic'

/** 只回填动作声明和配置表单共同允许的文本字段，不自动提交。 */
export function ChannelCandidatePicker({ channelId, enabled, form, action, schema }) {
  const { t } = useTranslation()
  const [status, setStatus] = useState('idle')
  const [items, setItems] = useState([])
  const allowed = new Map(schema.filter(f => f.type === 'string' && action.fields.includes(f.key))
    .map(f => [f.key, getLocalizedField(f, 'label') || f.key]))
  if (!allowed.size) return null
  const blocked = !channelId || !enabled
  const load = async () => {
    setStatus('loading')
    setItems([])
    try {
      const { data } = await getChannelActionCandidates(channelId, action.key)
      const candidates = data.candidates.filter(c => allowed.has(c?.field) && typeof c.value === 'string' && c.value.trim())
      setItems(candidates)
      setStatus(candidates.length ? 'ready' : 'empty')
    } catch {
      setStatus('error')
    }
  }
  const hint = blocked ? 'actionSaveFirst' : { empty: 'actionEmpty', error: 'actionFailed', ready: 'actionFillHint' }[status]
  return (
    <Form.Item extra={[hint && t(`notification.${hint}`), getLocalizedField(action, 'description')].filter(Boolean).join(' ')}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Button disabled={blocked} loading={status === 'loading'} onClick={load}>
          {getLocalizedField(action, 'label')}
        </Button>
        {!blocked && items.length > 0 && <Select
          style={{ width: '100%' }} value={null} placeholder={t('notification.actionChoose')}
          aria-label={t('notification.actionChoose')}
          options={items.map(({ field, value }, index) => ({ value: index, label: `${allowed.get(field)}: ${value}` }))}
          onChange={index => {
            const item = items[index]
            if (allowed.has(item?.field)) form.setFieldValue(['config', item.field], item.value)
          }}
        />}
      </Space>
    </Form.Item>
  )
}
