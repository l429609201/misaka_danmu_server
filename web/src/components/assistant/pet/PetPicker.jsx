import { useRef, useState } from 'react'
import { Alert, Avatar, Button, Input, Modal, Popconfirm, Select, Space, Switch, message } from 'antd'
import { useTranslation } from 'react-i18next'
import api from '@/apis/fetch'
import { AVATAR_IMG, getPetImage, getPetLabel, PET_STATES } from './petActions'
import { PetStage } from './PetStage'
import { PersonaEditor } from './PersonaEditor'
import PetMarket from './PetMarket'
import { exportPet, importPet } from './petAssets'
import { fetchPet, petsUrl, useAppearance } from './useAppearance'

const empty = () => ({ name: '', mode: 'renderer', images: {} })
const readImage = file => new Promise((resolve, reject) => {
  const reader = new FileReader()
  reader.onload = () => resolve(reader.result)
  reader.onerror = reject
  reader.readAsDataURL(file)
})

/** 管理共享形象库、个人选择和人设绑定。 */
export function AppearanceSettings() {
  const appearance = useAppearance(true, true)
  return <PetPicker appearance={appearance} inline />
}

// 设置页直接展示形象列表，聊天头像继续沿用弹窗，二者共享编辑与选择逻辑。
export function PetPicker({ appearance, inline = false }) {
  const { t } = useTranslation()
  const tr = key => t(`assistant.appearance.${key}`)
  const { pet, catalog, failed, reload, refreshAfterSave = reload } = appearance
  const [open, setOpen] = useState(inline)
  const [profiles, setProfiles] = useState(false)
  const [market, setMarket] = useState(false)
  const fileInput = useRef(null)
  const [original, setOriginal] = useState(null)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState(null)
  const [slot, setSlot] = useState('idle')
  const [preview, setPreview] = useState('idle')
  const [groups, setGroups] = useState(undefined)
  const [modelPath, setModelPath] = useState('')
  const live = draft?.mode === 'live2d'
  const codex = draft?.mode === 'codex'
  const managed = draft?.managed === true
  const motionKey = live ? 'live' : codex ? 'codex' : null
  const canSave = draft?.name.trim() && draft.images.idle &&
    (!live || managed || (groups && draft.live?.path === modelPath.trim()))
  const builtin = { key: 'builtin', name: tr('builtin'), preview: getPetImage('idle') }
  const items = [builtin, ...(catalog?.items || [])]
  const global = items.find(item => item.key === catalog?.default) || builtin
  // 跟随是账号偏好，不是额外的形象；关闭跟随时固定当前全局选择。
  const following = catalog?.selection === 'default'
  const selectedKey = following ? global.key : catalog?.selection
  const run = async (action, error = 'error') => {
    setBusy(true)
    try { return await action() } catch (e) {
      message.error(e.code === 400 ? e.message : tr(error))
      return false
    }
    finally { setBusy(false) }
  }
  const edit = value => {
    setOriginal(value)
    setMarket(false)
    setGroups(undefined); setModelPath(value?.live?.path || '')
    setSlot('idle'); setPreview('idle'); setDraft(value)
  }
  // 导入只写入共享库并打开预览，不替换当前账号或人设的选择。
  const install = file => run(async () => {
    if (!/\.(zip|png|webp)$/i.test(file.name) || !file.size || file.size > 32 * 1024 * 1024) {
      message.error(tr('importLimits'))
      return false
    }
    const imported = await importPet(file)
    await reload(true)
    edit(imported)
    message.success(tr('imported'))
    return true
  }, 'importError')
  const choose = (key, scope) => run(async () => {
    await api.put(`${petsUrl}/selection`, { key, scope })
    edit(null)
    await refreshAfterSave(true)
  })
  const save = (use = false) => run(async () => {
    const { name, mode, images, key } = draft
    const { data } = await api.post(key ? `${petsUrl}?key=${key}` : petsUrl, {
      name, mode, images, managed, live: live ? draft.live : undefined, codex: codex ? draft.codex : undefined,
    })
    edit(null)
    try {
      if (use) await api.put(`${petsUrl}/selection`, { key: data.key, scope: 'user' })
    } finally { await refreshAfterSave(true) }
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
  const content = <>
      {failed && <Alert type="warning" message={tr('fallback')} action={<Button disabled={busy} onClick={() => run(() => reload(true))}>{tr('retry')}</Button>} />}
      {!profiles && catalog?.persona?.pet && <Alert type="info" message={tr('bound')} />}
      {profiles ? <PersonaEditor pets={items} busy={busy} setBusy={setBusy} reload={refreshAfterSave} back={() => setProfiles(false)} />
      : draft ? <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="info" message={tr('limits')} description={tr('shared')} />
        <Input placeholder={tr('name')} value={draft.name} maxLength={40} disabled={busy}
          onChange={e => setDraft({ ...draft, name: e.target.value })} />
        <Select style={{ width: '100%' }} value={draft.mode} disabled={busy || managed || codex}
          options={(managed || codex ? [draft.mode] : ['renderer', 'stage', 'live2d']).map(value => ({ value, label: tr(value) }))}
          onChange={mode => { setGroups(undefined); setPreview('idle'); setDraft({ ...draft, mode }); setSlot('idle') }} />
        {live && !managed && <>
          <Alert type="info" message={tr('liveHint')} />
          <Space.Compact style={{ width: '100%' }}>
            <Input placeholder="model/model.model3.json" value={modelPath} disabled={busy}
              onChange={e => setModelPath(e.target.value)} />
            <Button disabled={busy || !modelPath.trim().endsWith('.model3.json') || !draft.images.idle}
              onClick={() => {
                setGroups(undefined)
                const path = modelPath.trim()
                const actions = draft.live?.path === path ? draft.live.actions : {}
                setDraft({ ...draft, live: { path, actions }, revision: (draft.revision || 0) + 1 })
              }}>{tr('loadModel')}</Button>
          </Space.Compact>
        </>}
        {motionKey && groups === null && <Alert type="warning" message={tr(live ? 'liveError' : 'codexError')} />}
        {codex && <Space>Codex v{draft.codex.version}
          <Switch aria-label={tr('randomIdle')} disabled={busy} checked={draft.codex.randomIdle !== false}
            onChange={randomIdle => setDraft({ ...draft, codex: { ...draft.codex, randomIdle } })} />
          {tr('randomIdle')}
        </Space>}
        <div className="pet-preview">
          {draft.images.idle && <PetStage key={draft.revision || draft.key || 'new'} pet={draft} size={104} state={preview} onGroups={setGroups} />}
          <Select value={preview} aria-label={tr('state')} disabled={busy} style={{ width: 150 }} onChange={setPreview}
            options={(motionKey ? [...PET_STATES, 'tap', 'drag'] : PET_STATES).map(value => ({ value, label: label(value) }))} />
          {motionKey && groups?.length > 0 && <Select allowClear disabled={busy} aria-label={tr('motion')} style={{ width: 180 }} placeholder={tr('autoMotion')}
            value={draft[motionKey].actions?.[preview]} options={groups.map(value => ({ value, label: value }))}
            onChange={group => {
              const motion = draft[motionKey]
              const actions = { ...motion.actions, [preview]: group }
              setDraft({ ...draft, [motionKey]: { ...motion, actions } })
            }} />}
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
        <Space wrap><Button disabled={busy} onClick={() => edit(null)}>{tr('back')}</Button>
          <Button disabled={busy || !canSave} onClick={() => save()}>{tr('save')}</Button>
          {/* 仅预览后使用无需重写共享包；编辑后明确提示会同时保存。 */}
          {draft.key && original === draft ?
            <Button type="primary" disabled={busy} onClick={() => choose(draft.key, 'user')}>{tr('use')}</Button> :
            <Button type="primary" disabled={busy || !canSave} onClick={() => save(true)}>{tr('saveUse')}</Button>}
        </Space>
      </Space> : <>
        <p>{tr('hint')}</p>
        <Space wrap>
          <input hidden ref={fileInput} type="file" accept=".zip,.png,.webp" disabled={busy}
            onChange={e => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) install(file)
            }} />
          <Button type="primary" disabled={busy} onClick={() => fileInput.current.click()}>{tr('import')}</Button>
          <Button disabled={busy} aria-expanded={market} onClick={() => setMarket(!market)}>{tr(market ? 'closeMarket' : 'market')}</Button>
          <Button disabled={busy} onClick={() => edit(empty())}>{tr('add')}</Button>
          <Button disabled={busy} onClick={() => setProfiles(true)}>{tr('personas')}</Button></Space>
        <p>{tr('importLimits')}</p>
        {open && market && <PetMarket busy={busy} onInstall={install} />}
        <Space wrap>
          <Switch aria-label={tr('follow')} checked={following} disabled={busy || !catalog || global.broken}
            onChange={checked => choose(checked ? 'default' : global.key, 'user')} />
          {tr('follow')}
        </Space>
        {items.map(item => <div key={item.key} className="pet-choice">
          {/* 与悬浮入口共用实时御坂，关闭弹窗后不保留动画循环。 */}
          {item.key === 'builtin' && open ? <PetStage size={96} floating={false} />
            : item.preview && <img width={96} height={116} style={{ objectFit: 'contain' }} src={item.preview} alt="" />}
          <div style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
            <strong>{item.name}</strong> {item.mode && tr(item.mode)} {item.broken && tr('error')}
            <div><Space wrap size={4}>
              <Button size="small" type={selectedKey === item.key ? 'primary' : 'default'} disabled={busy || item.broken}
                onClick={() => { if (selectedKey !== item.key) choose(item.key, 'user') }}>{selectedKey === item.key ? tr('selected') : tr('use')}</Button>
              <Popconfirm title={tr('confirmGlobal')} onConfirm={() => choose(item.key, 'global')}>
                <Button size="small" disabled={busy || item.broken || catalog?.default === item.key}>{catalog?.default === item.key ? tr('global') : tr('setGlobal')}</Button>
              </Popconfirm>
              {item.key !== 'builtin' && <>
                <Button size="small" disabled={busy || item.broken} onClick={() => run(async () => edit(await fetchPet(item.key)))}>{tr('edit')}</Button>
                <Button size="small" disabled={busy || item.broken} onClick={() => run(() => exportPet(item.key), 'exportError')}>{tr('export')}</Button>
                <Popconfirm title={tr('confirmDelete')} onConfirm={() => run(async () => {
                   await api.delete(`${petsUrl}/${item.key}`); await refreshAfterSave(true)
                })}><Button size="small" danger disabled={busy || catalog?.default === item.key}>{tr('remove')}</Button></Popconfirm>
              </>}
            </Space></div>
            {item.mode === 'live2d' && !item.managed && <small>{tr('liveExport')}</small>}
          </div>
        </div>)}
      </>}
  </>
  if (inline) return <section aria-label={tr('title')}>{content}</section>
  return <>
    <button type="button" className="pet-picker-trigger" title={tr('title')} aria-label={tr('title')}
      onClick={() => { setOpen(true); run(() => reload(true)) }}>
      <Avatar className="assistant-title-avatar" size={36} src={pet?.images.avatar || pet?.images.idle || AVATAR_IMG} />
    </button>
    <Modal open={open} title={tr('title')} width={580} zIndex={1200} footer={null}
      onCancel={() => { if (!busy) { edit(null); setProfiles(false); setOpen(false); appearance.closePicker() } }}>
      {content}
    </Modal>
  </>
}
