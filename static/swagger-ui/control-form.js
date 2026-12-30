// 表单只编辑 Swagger 的请求体，认证、确认头和执行仍由 Swagger 管理。
;(() => {
  const labels = {
    domain: '领域', action: '动作', limit: '返回条数', cursor: '起始位置', keyword: '关键词',
    searchType: '搜索方式', searchTerm: '关键词或外部 ID', mediaType: '媒体类型', season: '季', episode: '集数',
    provider: '数据源', providerName: '数据源名称', resultIndex: '候选索引（从 0 开始）', searchId: '搜索会话 ID',
    includeFiltered: '包含已过滤分集', id: '编号', title: '标题', name: '名称', type: '类型', status: '状态',
    animeId: '作品 ID', sourceId: '来源 ID', episodeId: '分集 ID', episodeIndex: '分集序号', taskId: '任务 ID',
    traceId: '链路 ID', region: '缓存区域', window: '时间范围', interval: '采样间隔', tail: '末尾行数',
    offset: '偏移量', filename: '日志文件名', operation: '操作', instanceId: '实例 ID', search: '搜索词',
    mediaId: '媒体 ID', url: '链接', content: '弹幕 XML', comments: '弹幕', episodes: '分集', groups: '剧集组',
    groupId: '剧集组 ID', force: '强制执行', stream: '持续推送', tokenId: '令牌 ID', customToken: '自定义令牌',
    validityPeriod: '有效期', dailyCallLimit: '每日调用上限', key: '配置键', value: '配置值',
    limitPerSource: '每个来源的上限', mergeOutputEnabled: '合并输出', useProxy: '使用代理',
    searchTimeout: '搜索超时', enrichEnabled: '补全信息', enrichFields: '补全字段',
    episodeBlacklistRegex: '分集黑名单正则', logRawResponses: '记录原始响应',
  }
  const names = { keyword: '关键词', tv_series: '剧集', movie: '电影', true: '是', false: '否',
    all: '全部', pending: '等待中', running: '运行中', in_progress: '进行中', paused: '暂停', failed: '失败', completed: '已完成' }
  const node = (tag, text) => {
    const el = document.createElement(tag)
    if (text != null) el.textContent = text
    return el
  }
  const jsonSetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set
  let domains

  function mount(editor, domain) {
    const panel = node('section')
    panel.className = 'control-form'
    editor.before(panel)
    let writing = false
    const schemas = domains[domain]
    // 手工编辑 JSON 时以原文为准，不用旧表单覆盖未完成的修改。
    function render() {
      panel.replaceChildren()
      let body
      try { body = JSON.parse(editor.value) } catch { /* 手工输入中 */ }
      const schema = schemas[body?.action]
      const args = body?.arguments
      if (!schema?.properties || !args || typeof args !== 'object' || Array.isArray(args)) {
        panel.textContent = '正在手动编辑，请填写有效的动作和 arguments 对象。'
        return
      }
      const key = `${domain}.${body.action}`
      // 不将不完整的嵌套 JSON 当作结构化对象，也不在手动模式下重写原文。
      const resolve = field => ({ ...schema.$defs?.[field.$ref?.split('/').pop()], ...field })
      function supported(model, values) {
        return values && typeof values === 'object' && !Array.isArray(values) &&
          Object.entries(model.properties).every(([name, field]) => field.type !== 'array' ||
            values[name] === undefined || (Array.isArray(values[name]) && values[name].every(item => supported(resolve(field.items), item))))
      }
      if (!supported(schema, args)) {
        panel.textContent = '正在手动编辑，请检查列表和其中的对象格式。'
        return
      }
      const heading = node('strong', `参数填写 · ${key}`)
      const grid = node('div')
      grid.className = 'control-fields'
      const note = node('div')
      note.role = 'status'
      panel.append(heading, grid, note)
      const inputs = new Map()
      const choice = (input, options) => {
        input.replaceChildren(new Option('请选择 / 不传', ''))
        for (const value of options) {
          const caption = input.name === 'action' ? domains[args.domain][value].label : names[value]
          input.add(new Option(caption ? `${caption} · ${value}` : value, value))
        }
      }
      function fields(parent, model, values) {
        for (const [name, raw] of Object.entries(model.properties)) {
          const variants = raw.anyOf?.filter(x => x.type !== 'null') || [raw]
          const field = resolve(variants[0])
          const row = node('div')
          const title = labels[name] || raw.description?.split('。')[0] || name
          const label = node('label')
          const marker = node('b')
          label.append(title === name ? name : `${title} · ${name}`, marker)
          row.append(label)
          parent.append(row)
          if (field.type === 'array') {
            row.className = 'control-wide'
            marker.textContent = model.required?.includes(name) ? ' 必填' : ''
            const items = node('div')
            const add = node('button', `＋ 添加${title}`)
            add.type = 'button'
            row.append(items, add)
            function appendItem(item) {
              const box = node('div')
              box.className = 'control-fields control-item'
              const remove = node('button', '移除此项')
              remove.type = 'button'
              remove.onclick = () => {
                values[name].splice([...items.children].indexOf(box), 1)
                box.remove()
                sync()
              }
              fields(box, resolve(field.items), item)
              box.append(remove)
              items.append(box)
            }
            for (const item of values[name] || []) appendItem(item)
            add.onclick = () => {
              const item = {}
              ;(values[name] ??= []).push(item)
              appendItem(item)
              sync()
            }
            continue
          }
          let options = field.enum
          if (field.type === 'boolean') options = [true, false]
          if (name === 'includeFiltered') options = [0, 1]
          if (domain === 'catalog' && name === 'domain') options = Object.keys(domains)
          if (key === 'catalog.describe' && name === 'action') options = Object.keys(domains[args.domain] || {})
          const input = node(options ? 'select' : name === 'content' ? 'textarea' : 'input')
          input.name = name
          if (options) choice(input, options)
          else if (field.type === 'integer' && variants.length === 1) {
            input.type = 'number'
            input.step = '1'
            input.min = field.minimum ?? (field.exclusiveMinimum != null ? field.exclusiveMinimum + 1 : '')
            input.max = field.maximum ?? ''
          } else if (name === 'content') row.className = 'control-wide'
          if (raw.default != null) {
            if (options) input.options[0].text = `不传（默认：${raw.default}）`
            else input.placeholder = `默认：${raw.default}`
          }
          if (name === 'includeFiltered') {
            input.options[1].text = '否 · 0'
            input.options[2].text = '是 · 1'
          }
          if (field.minLength) input.minLength = field.minLength
          if (field.maxLength) input.maxLength = field.maxLength
          if (field.pattern && variants.length === 1) input.pattern = field.pattern === '\\S' ? '.*\\S.*' : field.pattern
          const suggestions = {
            validityPeriod: [...(body.action === 'updateToken' ? ['custom'] : []), 'permanent', '1d', '7d', '30d', '180d', '365d'],
            window: ['15m', '30m', '1h', '6h', '12h', '24h'], mediaServerType: ['emby', 'jellyfin', 'plex'],
            type: domain === 'system' ? ['help'] : ['tv_series', 'movie'],
          }[name]
          if (suggestions && !options) {
            const list = node('datalist')
            list.id = `${domain}-${name}-choices`
            for (const value of suggestions) list.append(new Option(value, value))
            input.setAttribute('list', list.id)
            row.append(list)
          }
          if (raw.description) row.append(node('small', raw.description))
          input.value = values[name] ?? ''
          label.append(input)
          if (values === args) inputs.set(name, { input, marker })
          else {
            input.required = model.required?.includes(name) || false
            marker.textContent = input.required ? ' 必填' : ' 可选'
          }
          input.oninput = () => {
            const value = input.value
            input.setCustomValidity('')
            if (value === '') delete values[name]
            else if (field.type === 'boolean') values[name] = value === 'true'
            else if (input.type === 'number' || name === 'includeFiltered') {
              if (!Number.isSafeInteger(Number(value))) {
                delete values[name]
                input.setCustomValidity('请输入安全范围内的整数')
              }
              else values[name] = Number(value)
            } else values[name] = value
            if (key === 'catalog.describe' && name === 'domain') {
              delete args.action
              choice(inputs.get('action').input, Object.keys(domains[value] || {}))
            }
            // 关键词不能当作元数据编号，切换搜索方式时清空上一个条件。
            if (key === 'danmaku.autoImport' && name === 'searchType') {
              delete args.searchTerm
              inputs.get('searchTerm').input.value = ''
            }
            sync()
          }
        }
      }
      function validate() {
        const required = new Set(schema.required)
        if (key === 'danmaku.autoImport') {
          inputs.get('searchTerm').input.placeholder = args.searchType === 'keyword' ? '输入作品名' : `输入 ${args.searchType || '元数据'} ID`
          if (args.searchType === 'keyword') required.add('mediaType')
        }
        if (['search.media', 'danmaku.autoImport'].includes(key) && args.episode != null) required.add('season')
        for (const [name, { input, marker }] of inputs) {
          input.required = required.has(name)
          marker.textContent = input.required ? ' 必填' : ' 可选'
          marker.className = input.required ? 'required' : ''
        }
        let error = ''
        if (key === 'diagnostic.fallbackTrace' && !!args.traceId === !!args.taskId) error = '链路 ID 和任务 ID 请只填一个。'
        if (key === 'search.metadata' && !!args.keyword === !!args.id) error = '关键词和编号请只填一个。'
        if (panel.querySelector(':invalid')) error ||= '请补齐必填项，并检查数字范围。'
        note.textContent = error || (inputs.size || grid.childElementCount ? '可选项留空不发送。请核对下方 JSON，再点击执行。' : '此动作无需填写参数。')
        note.className = error ? 'required' : ''
        return !error
      }
      function sync() {
        validate()
        // 使用原生 setter 触发 React 受控输入，确保执行时读取的是新值。
        writing = true
        try {
          jsonSetter.call(editor, JSON.stringify(body, null, 2))
          editor.dispatchEvent(new Event('input', { bubbles: true }))
        } finally { writing = false }
      }
      fields(grid, schema, args)
      validate()
    }
    editor.addEventListener('input', () => { if (!writing) render() })
    editor.addEventListener('control-refresh', render)
    render()
  }
  // 事件委托避免反复展开操作后旧表单被监听器持有。
  document.addEventListener('change', event => {
    if (!event.target.matches('.examples-select-element')) return
    const block = event.target.closest('.opblock')
    requestAnimationFrame(() => block?.querySelector('textarea.body-param__text')?.dispatchEvent(new Event('control-refresh')))
  })
  document.addEventListener('click', event => {
    if (!event.target.closest('button.execute')) return
    const panel = event.target.closest('.opblock')?.querySelector('.control-form')
    if (panel?.querySelector('.required[role=status]')) {
      event.stopPropagation()
      panel.querySelector(':invalid')?.reportValidity()
      panel.scrollIntoView({ block: 'center' })
    }
  }, true)
  // 只在 Swagger 展开操作或重新进入试用时挂载，不监听响应文本的变化。
  function attach() {
    for (const editor of document.querySelectorAll('.opblock.is-open textarea.body-param__text')) {
      if (editor.previousElementSibling?.classList.contains('control-form')) continue
      if (!domains) {
        const paths = ui.specSelectors.specJson().get('paths').toJS()
        domains = Object.fromEntries(Object.entries(paths).map(([path, { post }]) => {
          const schemas = post['x-action-schemas']
          const examples = post.requestBody.content['application/json'].examples
          for (const [action, schema] of Object.entries(schemas)) schema.label = examples[action].summary.split(' · ')[0]
          return [path.split('/').pop(), schemas]
        }))
      }
      const block = editor.closest('.opblock')
      const domain = block.querySelector('.opblock-summary-path').textContent.trim().split('/').pop()
      if (domains[domain]) mount(editor, domain)
    }
  }
  new MutationObserver(records => {
    if (records.some(r => [...r.addedNodes].some(n => n.matches?.('textarea.body-param__text') || n.querySelector?.('textarea.body-param__text')))) attach()
  }).observe(document.querySelector('#swagger-ui'), { subtree: true, childList: true })
  attach()
})()
