import { useEffect, useState } from 'react'
import { Alert, Button, Input, Popconfirm, Select, Space, Spin, message } from 'antd'
import { useTranslation } from 'react-i18next'
import api from '@/apis/fetch'

const url = '/api/ui/assistant/personas'
const builtin = 'misaka_20001'

export function PersonaEditor({ pets, busy, setBusy, reload, back }) {
  const { t } = useTranslation()
  const tr = key => t(`assistant.appearance.${key}`)
  const [book, setBook] = useState(null)
  const [error, setError] = useState(false)
  const [draft, setDraft] = useState(null)
  useEffect(() => {
    // 离开编辑器即释放提示词，不把正文常驻在悬浮助手里。
    const controller = new AbortController()
    api.get(url, {}, { signal: controller.signal, timeout: 8000 }).then(({ data }) => {
      if (!controller.signal.aborted) setBook(data)
    }).catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [])
  const save = async (items, selected) => {
    setBusy(true)
    try {
      const { data } = await api.put(url, { revision: book.revision, selected, items })
      setBook(data)
      setDraft(null)
      await reload(true)
    } catch (e) {
      message.error(tr(e.code === 409 ? 'conflict' : 'personaError'))
    } finally { setBusy(false) }
  }
  const submit = () => {
    const item = { ...draft, name: draft.name.trim(), prompt: draft.prompt.trim() }
    if (!item.key) {
      item.key = Array.from(crypto.getRandomValues(new Uint8Array(12)), n => n.toString(16).padStart(2, '0')).join('')
      return save([...book.items, item], book.selected)
    }
    return save(book.items.map(p => p.key === item.key ? item : p), book.selected)
  }
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Button disabled={busy} onClick={() => draft ? setDraft(null) : back()}>{tr('back')}</Button>
    <Alert type={error ? 'error' : 'info'} message={tr(error ? 'personaError' : 'personaHint')} />
    {!error && !book && <Spin />}
    {draft ? <>
      <Input value={draft.name} disabled={busy} maxLength={40} placeholder={tr('personaName')}
        onChange={e => setDraft({ ...draft, name: e.target.value })} />
      <Input.TextArea value={draft.prompt} disabled={busy} rows={6} maxLength={2000} showCount placeholder={tr('style')}
        onChange={e => setDraft({ ...draft, prompt: e.target.value })} />
      <Select style={{ width: '100%', marginTop: 16 }} disabled={busy} value={draft.pet || ''}
        options={[{ value: '', label: tr('unbound') }, ...pets.filter(p => !p.broken).map(p => ({ value: p.key, label: p.name }))]}
        onChange={pet => setDraft({ ...draft, pet: pet || null })} />
      <Button type="primary" loading={busy} disabled={!draft.name.trim() || !draft.prompt.trim()} onClick={submit}>{tr('save')}</Button>
    </> : book && <>
      <Button disabled={busy || book.items.length >= 16} onClick={() => setDraft({ name: '', prompt: '', pet: null })}>{tr('newPersona')}</Button>
      {[{ key: builtin, name: tr('builtin') }, ...book.items].map(p => <div key={p.key} className="pet-choice">
        <strong style={{ overflowWrap: 'anywhere' }}>{p.name}</strong>
        <Space wrap>
          <Button size="small" disabled={busy || p.key === book.selected} onClick={() => save(book.items, p.key)}>{tr(p.key === book.selected ? 'selected' : 'use')}</Button>
          {p.key !== builtin && <>
            <Button size="small" disabled={busy} onClick={() => setDraft(p)}>{tr('edit')}</Button>
            <Popconfirm title={tr('deletePersona')} onConfirm={() => save(book.items.filter(item => item.key !== p.key), p.key === book.selected ? builtin : book.selected)}>
              <Button size="small" disabled={busy} danger>{tr('remove')}</Button>
            </Popconfirm>
          </>}
        </Space>
      </div>)}
    </>}
  </Space>
}
