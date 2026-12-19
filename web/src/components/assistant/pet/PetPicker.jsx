import { useState } from 'react'
import { Alert, Avatar, Button, Input, Modal, Popconfirm, Select, Space, message } from 'antd'
import { useTranslation } from 'react-i18next'
import api from '@/apis/fetch'
import { AVATAR_IMG, getPetImage, getPetLabel, PET_STATES } from './petActions'
import { PetStage } from './PetStage'
import { PersonaEditor } from './PersonaEditor'
import { fetchPet, petsUrl } from './useAppearance'

const empty = () => ({ name: '', mode: 'renderer', images: {} })
const readImage = file => new Promise((resolve, reject) => {
  const reader = new FileReader()
  reader.onload = () => resolve(reader.result)
  reader.onerror = reject
  reader.readAsDataURL(file)
})

export function PetPicker({ appearance }) {
  const { t } = useTranslation()
  const tr = key => t(`assistant.appearance.${key}`)
  const { pet, catalog, failed, reload } = appearance
  const [open, setOpen] = useState(false)
  const [profiles, setProfiles] = useState(false)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState(null)
  const [slot, setSlot] = useState('idle')
  const [preview, setPreview] = useState('idle')
  const builtin = { key: 'builtin', name: tr('builtin'), preview: getPetImage('idle') }
  const items = [builtin, ...(catalog?.items || [])]
  const global = items.find(item => item.key === catalog?.default) || builtin
  const choices = [{ ...global, key: 'default', name: `${tr('follow')} · ${global.name}` }, ...items]
  const run = async action => {
    setBusy(true)
    try { await action() } catch (e) { message.error(e.code === 400 ? e.message : tr('error')) }
    finally { setBusy(false) }
  }
  const edit = value => { setSlot('idle'); setPreview('idle'); setDraft(value) }
  const choose = (key, scope) => run(async () => {
    await api.put(`${petsUrl}/selection`, { key, scope })
    await reload(true)
  })
  const save = () => run(async () => {
    const { name, mode, images, key } = draft
    await api.post(key ? `${petsUrl}?key=${key}` : petsUrl, { name, mode, images })
    edit(null)
    await reload(true)
  })
  const label = name => PET_STATES.includes(name) ? getPetLabel(name, t) : tr(name)
  const slots = [...PET_STATES, 'avatar', ...(draft?.mode === 'stage' ? ['walk', 'peekLeft', 'peekRight'] : [])]
  const upload = e => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    run(async () => {
      if (file.size > 4500000 || !['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) return message.error(tr('limits'))
      const src = await readImage(file)
      const images = { ...draft.images, [slot]: src }
      if (Object.values(images).reduce((sum, s) => sum + s.length, 0) > 6291456) return message.error(tr('limits'))
      setDraft({ ...draft, images })
      if (PET_STATES.includes(slot)) setPreview(slot)
    })
  }
  return <>
    <button type="button" className="pet-picker-trigger" title={tr('title')} aria-label={tr('title')}
      onClick={() => { setOpen(true); run(() => reload(true)) }}>
      <Avatar className="assistant-title-avatar" size={36} src={pet?.images.avatar || pet?.images.idle || AVATAR_IMG} />
    </button>
    <Modal open={open} title={tr('title')} width={580} zIndex={1200} footer={null}
      onCancel={() => { if (!busy) { edit(null); setProfiles(false); setOpen(false); appearance.closePicker() } }}>
      {failed && <Alert type="warning" message={tr('fallback')} action={<Button onClick={() => run(() => reload(true))}>{tr('retry')}</Button>} />}
      {profiles ? <PersonaEditor pets={items} busy={busy} setBusy={setBusy} reload={reload} back={() => setProfiles(false)} />
      : draft ? <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="info" message={tr('limits')} description={tr('shared')} />
        <Input placeholder={tr('name')} value={draft.name} maxLength={40} disabled={busy}
          onChange={e => setDraft({ ...draft, name: e.target.value })} />
        <Select style={{ width: '100%' }} value={draft.mode} disabled={busy}
          options={['renderer', 'stage'].map(value => ({ value, label: tr(value) }))}
          onChange={mode => { setDraft({ ...draft, mode }); setSlot('idle') }} />
        <div className="pet-preview">
          {draft.images.idle && <PetStage key={draft.key || 'new'} pet={draft} size={104} state={preview} />}
          <Select value={preview} style={{ minWidth: 140 }} onChange={setPreview}
            options={PET_STATES.map(value => ({ value, label: label(value) }))} />
        </div>
        <Space wrap>
          <Select value={slot} disabled={busy} style={{ minWidth: 155 }} onChange={setSlot}
            options={slots.map(value => ({ value, label: `${draft.images[value] ? '✓ ' : ''}${label(value)}${value === 'idle' ? ' *' : ''}` }))} />
          <input type="file" aria-label={label(slot)} accept="image/png,image/webp,image/jpeg" disabled={busy} onChange={upload} style={{ maxWidth: '100%' }} />
          {draft.images[slot] && <><img src={draft.images[slot]} width={68} alt={label(slot)} />
            <Button disabled={busy} onClick={() => {
              const images = { ...draft.images }; delete images[slot]; setDraft({ ...draft, images })
            }}>{tr('clear')}</Button></>}
        </Space>
        <Space><Button disabled={busy} onClick={() => edit(null)}>{tr('back')}</Button>
          <Button type="primary" loading={busy} disabled={!draft.name.trim() || !draft.images.idle} onClick={save}>{tr('save')}</Button></Space>
      </Space> : <>
        <p>{tr('hint')}</p>
        {catalog?.persona?.pet && <Alert type="info" message={tr('bound')} />}
        <Space wrap><Button disabled={busy} onClick={() => edit(empty())}>{tr('add')}</Button>
          <Button disabled={busy} onClick={() => setProfiles(true)}>{tr('personas')}</Button></Space>
        {choices.map(item => <div key={item.key} className="pet-choice">
          {item.preview && <img width={60} height={72} style={{ objectFit: 'contain' }} src={item.preview} alt="" />}
          <div style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
            <strong>{item.name}</strong> {item.mode && tr(item.mode)} {item.broken && tr('error')}
            <div><Space wrap size={4}>
              <Button size="small" type={catalog?.selection === item.key ? 'primary' : 'default'} disabled={busy || item.broken}
                onClick={() => choose(item.key, 'user')}>{catalog?.selection === item.key ? tr('selected') : tr('use')}</Button>
              {item.key !== 'default' && <Popconfirm title={tr('confirmGlobal')} onConfirm={() => choose(item.key, 'global')}>
                <Button size="small" disabled={busy || item.broken || catalog?.default === item.key}>{catalog?.default === item.key ? tr('global') : tr('setGlobal')}</Button>
              </Popconfirm>}
              {!['builtin', 'default'].includes(item.key) && <>
                <Button size="small" disabled={busy || item.broken} onClick={() => run(async () => edit(await fetchPet(item.key)))}>{tr('edit')}</Button>
                <Popconfirm title={tr('confirmDelete')} onConfirm={() => run(async () => {
                  await api.delete(`${petsUrl}/${item.key}`); await reload(true)
                })}><Button size="small" danger disabled={busy || catalog?.default === item.key}>{tr('remove')}</Button></Popconfirm>
              </>}
            </Space></div>
          </div>
        </div>)}
      </>}
    </Modal>
  </>
}
