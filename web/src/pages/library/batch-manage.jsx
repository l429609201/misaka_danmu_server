import { useEffect, useState, useCallback, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Input, Button, Checkbox, Spin, Empty, message, Dropdown, Pagination, Popover, Modal, Tooltip, Card, Space } from 'antd'
import { DownOutlined } from '@ant-design/icons'
import { MyIcon } from '../../components/MyIcon'
import { useAtomValue } from 'jotai'
import { isMobileAtom } from '../../../store/index.js'
import {
  getIncrementalRefreshSources,
  getIncrementalRefreshTaskStatus,
  batchToggleIncrementalRefresh,
  batchSetFavorite,
  batchUnsetFavorite,
  toggleSourceIncremental,
  toggleSourceFavorite,
  toggleSourceFinished,
  batchSetSourceFinished,
  batchUnsetSourceFinished,
  deleteAnimeSource,
  getScheduledTaskList,
  getTaskBindings,
  addTaskBindings,
  removeTaskBindings,
  addScheduledTask,
} from '../../apis'
import dayjs from 'dayjs'
import { useDefaultPageSize } from '../../hooks/useDefaultPageSize'



export const BatchManagePage = () => {
  const { t } = useTranslation()
  const isMobile = useAtomValue(isMobileAtom)
  const defaultPageSize = useDefaultPageSize('refreshModal')

  // ---- State ----
  const [loading, setLoading] = useState(false)
  // why：滚动条默认隐藏、滚动时才显示——onScroll 给容器挂 scrolling 类，停止 800ms 后移除
  const scrollHideTimer = useRef(null)
  const handleListScroll = (e) => {
    const el = e.currentTarget
    el.classList.add('scrolling')
    clearTimeout(scrollHideTimer.current)
    scrollHideTimer.current = setTimeout(() => el.classList.remove('scrolling'), 800)
  }
  const [taskStatus, setTaskStatus] = useState(null)
  const [animeGroups, setAnimeGroups] = useState([])
  const [searchKeyword, setSearchKeyword] = useState('')
  const [selectedSourceIds, setSelectedSourceIds] = useState([])
  const [operationLoading, setOperationLoading] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(defaultPageSize || 20)
  const [favoriteFilter, setFavoriteFilter] = useState('all')
  const [refreshFilter, setRefreshFilter] = useState('all')
  const [typeFilter, setTypeFilter] = useState('all')
  const [finishedFilter, setFinishedFilter] = useState('all')
  const [sortBy, setSortBy] = useState('created')
  const [sortOrder, setSortOrder] = useState('desc')
  const [stats, setStats] = useState({ total: 0, totalSources: 0, refreshEnabled: 0, favorited: 0, maxFailures: 10 })
  const [deleteModalOpen, setDeleteModalOpen] = useState(false)
  const [deleteFiles, setDeleteFiles] = useState(true)
  // 调度绑定相关状态
  const [scheduledTasks, setScheduledTasks] = useState([])      // 所有可用定时任务列表
  const [sourceBindings, setSourceBindings] = useState({})      // {sourceId: [bindingInfo, ...]}
  const [bindingModalSourceId, setBindingModalSourceId] = useState(null)  // 当前打开绑定弹窗的 sourceId
  const [bindingModalLoading, setBindingModalLoading] = useState(false)

  useEffect(() => { if (defaultPageSize) setPageSize(defaultPageSize) }, [defaultPageSize])

  // ---- Fetch ----
  const fetchData = useCallback(async (params = {}) => {
    setLoading(true)
    try {
      const [sourcesRes, statusRes] = await Promise.all([
        getIncrementalRefreshSources({
          page: params.page ?? page,
          pageSize: params.pageSize ?? pageSize,
          keyword: params.keyword ?? searchKeyword,
          favoriteFilter: params.favoriteFilter ?? favoriteFilter,
          refreshFilter: params.refreshFilter ?? refreshFilter,
          typeFilter: params.typeFilter ?? typeFilter,
          finishedFilter: params.finishedFilter ?? finishedFilter,
          sortBy: params.sortBy ?? sortBy,
          sortOrder: params.sortOrder ?? sortOrder,
        }),
        getIncrementalRefreshTaskStatus(),
      ])
      const data = sourcesRes?.data || {}
      setAnimeGroups(data.list || [])
      setStats({
        total: data.total || 0,
        totalSources: data.totalSources || 0,
        refreshEnabled: data.refreshEnabled || 0,
        favorited: data.favorited || 0,
        maxFailures: data.maxFailures || 10,
      })
      setTaskStatus(statusRes?.data || null)
    } catch (error) {
      message.error(t('incrementalRefresh.loadFailed') + ': ' + error.message)
    } finally {
      setLoading(false)
    }
  }, [page, pageSize, searchKeyword, favoriteFilter, refreshFilter, typeFilter, finishedFilter, sortBy, sortOrder])

  useEffect(() => { fetchData({ page: 1 }) }, [])

  // 加载所有定时任务（用于绑定弹窗选项）
  useEffect(() => {
    getScheduledTaskList().then(res => {
      const tasks = res?.data || []
      // 只保留支持绑定的任务类型（追更 + 刷新）
      setScheduledTasks(tasks.filter(t =>
        t.jobType === 'incrementalRefresh' || t.jobType === 'refreshLatestEpisode'
      ))
    }).catch(() => {})
  }, [])


  // ---- Handlers ----
  const handleSearch = (value) => { setSearchKeyword(value); setPage(1); fetchData({ page: 1, keyword: value }) }
  const handleFilterChange = (key, value) => {
    const setters = { favoriteFilter: setFavoriteFilter, refreshFilter: setRefreshFilter, typeFilter: setTypeFilter, finishedFilter: setFinishedFilter }
    setters[key]?.(value); setPage(1); fetchData({ page: 1, [key]: value })
  }
  const handleSortChange = (key) => {
    if (key === sortBy) { const o = sortOrder === 'desc' ? 'asc' : 'desc'; setSortOrder(o); setPage(1); fetchData({ page: 1, sortOrder: o }) }
    else { setSortBy(key); setPage(1); fetchData({ page: 1, sortBy: key }) }
  }
  const handlePageChange = (p) => { setPage(p); fetchData({ page: p }) }
  const handlePageSizeChange = (s) => { setPageSize(s); setPage(1); fetchData({ page: 1, pageSize: s }) }

  // Toggle single source
  const handleToggleRefresh = async (sourceId) => {
    const group = animeGroups.find(g => g.sources.some(s => s.sourceId === sourceId))
    if (!group) return
    const source = group.sources.find(s => s.sourceId === sourceId)
    const newState = !source.incrementalRefreshEnabled
    setAnimeGroups(prev => prev.map(g => {
      if (g.animeId !== group.animeId) return g
      return { ...g, sources: g.sources.map(s => {
        if (s.sourceId === sourceId) return { ...s, incrementalRefreshEnabled: newState }
        if (newState) return { ...s, incrementalRefreshEnabled: false }
        return s
      }) }
    }))
    try { await toggleSourceIncremental({ sourceId }) }
    catch (e) { message.error(t('incrementalRefresh.operationFailed') + ': ' + e.message); fetchData() }
  }

  const handleToggleFavorite = async (sourceId) => {
    const group = animeGroups.find(g => g.sources.some(s => s.sourceId === sourceId))
    if (!group) return
    const source = group.sources.find(s => s.sourceId === sourceId)
    const newState = !source.isFavorited
    setAnimeGroups(prev => prev.map(g => {
      if (g.animeId !== group.animeId) return g
      return { ...g, sources: g.sources.map(s => {
        if (s.sourceId === sourceId) return { ...s, isFavorited: newState }
        if (newState) return { ...s, isFavorited: false }
        return s
      }) }
    }))
    try { await toggleSourceFavorite({ sourceId }) }
    catch (e) { message.error(t('incrementalRefresh.operationFailed') + ': ' + e.message); fetchData() }
  }

  const handleToggleFinished = async (sourceId) => {
    const group = animeGroups.find(g => g.sources.some(s => s.sourceId === sourceId))
    if (!group) return
    const source = group.sources.find(s => s.sourceId === sourceId)
    const newState = !source.isFinished
    setAnimeGroups(prev => prev.map(g => ({
      ...g, sources: g.sources.map(s => s.sourceId === sourceId ? { ...s, isFinished: newState } : s)
    })))
    try { await toggleSourceFinished({ sourceId }) }
    catch (e) { message.error(t('incrementalRefresh.operationFailed') + ': ' + e.message); fetchData() }
  }

  // 打开绑定弹窗：懒加载该源的绑定状态
  const handleOpenBindingModal = async (e, sourceId) => {
    e.stopPropagation()
    setBindingModalSourceId(sourceId)
    if (!sourceBindings[sourceId]) {
      setBindingModalLoading(true)
      try {
        // 并行查所有任务的绑定，找出包含此 sourceId 的任务
        const boundTaskIds = new Set()
        await Promise.all(scheduledTasks.map(async task => {
          try {
            const r = await getTaskBindings(task.taskId)
            const bindings = r?.data?.bindings || []
            if (bindings.some(b => b.sourceId === sourceId)) {
              boundTaskIds.add(task.taskId)
            }
          } catch {}
        }))
        setSourceBindings(prev => ({ ...prev, [sourceId]: [...boundTaskIds] }))
      } catch {}
      setBindingModalLoading(false)
    }
  }

  // 切换某个源对某个任务的绑定
  const handleToggleBinding = async (taskId, sourceId, currentlyBound) => {
    try {
      if (currentlyBound) {
        await removeTaskBindings(taskId, [sourceId])
      } else {
        await addTaskBindings(taskId, [sourceId])
      }
      // 更新本地缓存
      setSourceBindings(prev => {
        const cur = new Set(prev[sourceId] || [])
        if (currentlyBound) cur.delete(taskId)
        else cur.add(taskId)
        return { ...prev, [sourceId]: [...cur] }
      })
    } catch (e) {
      message.error(t('incrementalRefresh.operationFailed') + ': ' + e.message)
    }
  }

  // 新建任务后刷新任务列表，并自动绑定当前源
  const handleTaskCreated = async (newTaskId) => {
    try {
      const res = await getScheduledTaskList()
      const tasks = (res?.data || []).filter(t =>
        t.jobType === 'incrementalRefresh' || t.jobType === 'refreshLatestEpisode'
      )
      setScheduledTasks(tasks)
      // 自动绑定新任务到当前弹窗的源
      if (bindingModalSourceId && newTaskId) {
        await addTaskBindings(newTaskId, [bindingModalSourceId])
        setSourceBindings(prev => {
          const cur = new Set(prev[bindingModalSourceId] || [])
          cur.add(newTaskId)
          return { ...prev, [bindingModalSourceId]: [...cur] }
        })
      }
    } catch (e) {
      message.error(t('incrementalRefresh.operationFailed') + ': ' + e.message)
    }
  }

  // Batch operations
  const handleBatchOp = async (fn, successKey) => {
    if (selectedSourceIds.length === 0) { message.warning(t('incrementalRefresh.selectSourceFirst')); return }
    setOperationLoading(true)
    try { await fn({ sourceIds: selectedSourceIds }); message.success(t(successKey)); setSelectedSourceIds([]); fetchData() }
    catch (e) { message.error(t('incrementalRefresh.operationFailed') + ': ' + e.message) }
    finally { setOperationLoading(false) }
  }

  const handleBatchDelete = async () => {
    setOperationLoading(true)
    try {
      const cnt = selectedSourceIds.length
      await deleteAnimeSource({ sourceIds: selectedSourceIds, deleteFiles })
      message.success(t('incrementalRefresh.batchDeleteSubmitted', { count: cnt }))
      setSelectedSourceIds([]); setDeleteModalOpen(false); setDeleteFiles(true)
      const currentCount = animeGroups.flatMap(g => g.sources).length
      if (cnt >= currentCount && page > 1) { setPage(page - 1); fetchData({ page: page - 1 }) }
      else fetchData()
    } catch (e) { message.error(t('incrementalRefresh.operationFailed') + ': ' + e.message) }
    finally { setOperationLoading(false) }
  }

  const handleSelectAll = () => setSelectedSourceIds(animeGroups.flatMap(g => g.sources.map(s => s.sourceId)))
  const handleDeselectAll = () => setSelectedSourceIds([])
  const toggleGroupSelection = (group) => {
    const ids = group.sources.map(s => s.sourceId)
    const allSelected = ids.every(id => selectedSourceIds.includes(id))
    if (allSelected) {
      setSelectedSourceIds(prev => prev.filter(id => !ids.includes(id)))
    } else {
      setSelectedSourceIds(prev => [...new Set([...prev, ...ids])])
    }
  }

  // ---- Computed ----
  const finishedCount = animeGroups.reduce((acc, g) => acc + g.sources.filter(s => s.isFinished).length, 0)
  const getPoster = (group) => {
    let src = group.localImagePath || group.imageUrl
    if (src?.startsWith('/images/')) src = src.replace('/images/', '/data/images/')
    return src
  }

  // ---- Render ----
  const taskChip = () => {
    if (!taskStatus || !taskStatus.exists) return (
      <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold border border-gray-300/20 bg-gray-500/15 text-gray-700 dark:text-gray-200">
        <span className="w-1.5 h-1.5 rounded-full bg-current" /> {t('batchManage.taskNotConfigured')}
      </span>
    )
    if (!taskStatus.enabled) return (
      <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold border border-yellow-500/20 bg-yellow-500/8 text-yellow-500">
        <span className="w-1.5 h-1.5 rounded-full bg-current" /> {t('batchManage.taskDisabled')}
      </span>
    )
    return (
      <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold border border-green-500/20 bg-green-500/8 text-green-500">
        <span className="w-1.5 h-1.5 rounded-full bg-current animate-pulse" /> {t('batchManage.taskEnabled')}
        {taskStatus.nextRunTime && <span className="opacity-60 ml-1">· {t('batchManage.nextRun')} {dayjs(taskStatus.nextRunTime).format('MM-DD HH:mm')}</span>}
      </span>
    )
  }

  return (
    <div className="my-6">
      {/* why：原来是 <Card>，但 wallpaper-acg / liquid-glass 等主题对 .ant-card 施加了强制白色背景，
          把整个批量管理区域盖成实色白，壁纸/玻璃效果完全透不出来。
          换成 div.batch-manage-panel，背景完全由 CSS 主题规则控制；
          圆角和边框也在这里定义，内层表格容器不再重复。*/}
      <div className="batch-manage-panel rounded-2xl border border-gray-200 dark:border-white/6 p-6">


      {/* 页头 */}
      {/* why：改成与弹幕库卡片抬头（ant-card-head）一致——通栏标题栏 + 底部分隔线，
          标题 16px 半粗居左，状态徽章紧随，描述文字靠右；用负外边距抵消 panel 的 p-6，
          让分隔线贴到面板边缘，观感与 antd Card 头部完全对齐 */}
      <div className="-mx-6 -mt-6 mb-6 px-6 py-4 border-b border-gray-200 dark:border-white/6 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 flex-wrap min-w-0">
          <h1 className="text-base font-semibold truncate">{t('batchManage.title')}</h1>
          {taskChip()}
        </div>
        <p className="text-xs text-gray-700 dark:text-gray-200 truncate hidden sm:block m-0">{t('batchManage.pageDesc')}</p>
      </div>


      {/* 统计徽章 — 卡片上方整行 */}
      <div className="flex items-center justify-between gap-2 mb-3">
        {[
          { iconName: 'yuan', iconColor: '#818cf8', label: t('batchManage.statTotal'), value: stats.totalSources },
          { iconName: 'refresh', iconColor: '#4ade80', label: t('batchManage.statRefreshing'), value: stats.refreshEnabled },
          { iconName: 'favorites-fill', iconColor: '#facc15', label: t('batchManage.statFavorited'), value: stats.favorited },
          { iconName: 'wanjie1', iconColor: '#60a5fa', label: t('batchManage.statFinished'), value: finishedCount },
        ].map((s, i) => (
          // why：不写 bg-*，背景完全交给 CSS 控制，壁纸主题下才不会被 Tailwind utilities 层压过
          <div key={i} className="batch-stat-badge flex-1 flex items-center justify-between px-2.5 py-1.5 rounded-lg border border-gray-200 dark:border-white/6 text-xs cursor-default min-w-0">
            <div className="flex items-center gap-1 min-w-0">
              <MyIcon icon={s.iconName} size={13} color={s.iconColor} />
              <span className="text-gray-700 dark:text-gray-200 truncate">{s.label}</span>
            </div>
            <span className="font-bold tabular-nums ml-1">{s.value}</span>
          </div>
        ))}
      </div>

      {/* 主内容区 */}
      <div>
        {/* 表格面板 */}
        {/* why：外层已是 batch-manage-panel，这里只需 overflow-hidden + 移动端高度限制 */}
        <div className={`overflow-hidden ${isMobile ? 'flex flex-col max-h-[calc(100vh-300px)]' : ''}`}>
          {/* 工具栏 */}
          {/* why：与下方表头一致——去掉通栏 border-b，改用圆角长条包裹，
              背景复用 batch-manage-header 的各主题磨砂规则 */}
          <div className="px-4 sm:px-5 py-2.5 mx-2 mt-2 rounded-full border border-gray-200 dark:border-white/6 flex items-center gap-2 flex-wrap batch-manage-header">
            {(() => {
              const allIds = animeGroups.flatMap(g => g.sources.map(s => s.sourceId))
              const allSelected = allIds.length > 0 && allIds.every(id => selectedSourceIds.includes(id))
              return (
                <button
                  className={`px-3.5 py-1 rounded-full text-xs font-medium border transition flex items-center gap-1 ${allSelected ? 'border-transparent shadow-sm' : 'border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200'}`}
                  style={allSelected ? { backgroundColor: 'color-mix(in srgb, var(--color-primary) 12%, transparent)', color: 'var(--color-primary)', borderColor: 'color-mix(in srgb, var(--color-primary) 30%, transparent)' } : undefined}
                  onClick={() => allSelected ? handleDeselectAll() : handleSelectAll()}
                >
                  {allSelected ? '☑' : '☐'} {allSelected ? t('batchManage.sidebarDeselectAll') : t('batchManage.sidebarSelectAll')}
                </button>
              )
            })()}
            <Dropdown menu={{ items: [
              { key: 'all', label: t('incrementalRefresh.allTypes') },
              { key: 'movie', label: t('batchManage.typeMovie') },
              { key: 'tv_series', label: t('batchManage.typeTV') },
            ], selectedKeys: [typeFilter], onClick: ({ key }) => handleFilterChange('typeFilter', key) }} trigger={['click']}>
              <button className={`px-3.5 py-1 rounded-full text-xs font-medium border transition ${typeFilter !== 'all' ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border-indigo-500/30' : 'border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200'}`}>
                {t('incrementalRefresh.type')} ▾
              </button>
            </Dropdown>
            <Dropdown menu={{ items: [
              { key: 'all', label: t('incrementalRefresh.all') },
              { key: 'enabled', label: t('incrementalRefresh.refreshed') },
              { key: 'disabled', label: t('incrementalRefresh.notRefreshed') },
            ], selectedKeys: [refreshFilter], onClick: ({ key }) => handleFilterChange('refreshFilter', key) }} trigger={['click']}>
              <button className={`px-3.5 py-1 rounded-full text-xs font-medium border transition ${refreshFilter !== 'all' ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border-indigo-500/30' : 'border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200'}`}>
                {t('batchManage.colRefresh')} ▾
              </button>
            </Dropdown>
            <Dropdown menu={{ items: [
              { key: 'all', label: t('incrementalRefresh.all') },
              { key: 'favorited', label: t('incrementalRefresh.favoritedFilter') },
              { key: 'unfavorited', label: t('incrementalRefresh.unfavorited') },
            ], selectedKeys: [favoriteFilter], onClick: ({ key }) => handleFilterChange('favoriteFilter', key) }} trigger={['click']}>
              <button className={`px-3.5 py-1 rounded-full text-xs font-medium border transition ${favoriteFilter !== 'all' ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border-indigo-500/30' : 'border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200'}`}>
                {t('batchManage.colFavorite')} ▾
              </button>
            </Dropdown>
            <Dropdown menu={{ items: [
              { key: 'all', label: t('incrementalRefresh.all') },
              { key: 'finished', label: t('incrementalRefresh.finishedFilter') },
              { key: 'unfinished', label: t('incrementalRefresh.unfinished') },
            ], selectedKeys: [finishedFilter], onClick: ({ key }) => handleFilterChange('finishedFilter', key) }} trigger={['click']}>
              <button className={`px-3.5 py-1 rounded-full text-xs font-medium border transition ${finishedFilter !== 'all' ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border-indigo-500/30' : 'border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200'}`}>
                {t('batchManage.colFinished')} ▾
              </button>
            </Dropdown>
            <div className={isMobile ? 'flex gap-2 items-center w-full mt-1' : 'ml-auto flex gap-2 items-center'}>
              <Popover content={<div style={{ width: 200 }}><Input placeholder={t('incrementalRefresh.searchPlaceholder')} allowClear value={searchKeyword} onChange={e => setSearchKeyword(e.target.value)} onPressEnter={e => handleSearch(e.target.value)} autoFocus /></div>} trigger="click" placement="bottom">
                <button className={`px-3.5 py-1 rounded-full text-xs font-medium border transition ${searchKeyword ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border-indigo-500/30' : 'border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200'}`}>
                  🔍 {searchKeyword || t('incrementalRefresh.search')}
                </button>
              </Popover>
              <Dropdown menu={{ items: [
                { key: 'created', label: t('incrementalRefresh.sortCreated') },
                { key: 'title', label: t('incrementalRefresh.sortTitle') },
              ], selectedKeys: [sortBy], onClick: ({ key }) => handleSortChange(key) }} trigger={['click']}>
                <button className="px-3.5 py-1 rounded-full text-xs font-medium border border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200 transition">
                  {sortBy === 'created' ? t('incrementalRefresh.sortCreated') : t('incrementalRefresh.sortTitle')} {sortOrder === 'asc' ? '↑' : '↓'}
                </button>
              </Dropdown>
              <Dropdown menu={{ items: [
                  { key: 'selectAll', label: `☑️ ${t('batchManage.sidebarSelectAll')}`, onClick: handleSelectAll },
                  { key: 'deselectAll', label: `⬜ ${t('batchManage.sidebarDeselectAll')}`, onClick: handleDeselectAll },
                  { type: 'divider' },
                  { key: 'refreshEnable', label: `${t('batchManage.sidebarBatchRefresh')} › ${t('batchManage.enable')}`, onClick: () => handleBatchOp(d => batchToggleIncrementalRefresh({ ...d, enabled: true }), 'incrementalRefresh.batchEnableSuccess') },
                  { key: 'refreshDisable', label: `${t('batchManage.sidebarBatchRefresh')} › ${t('batchManage.disable')}`, onClick: () => handleBatchOp(d => batchToggleIncrementalRefresh({ ...d, enabled: false }), 'incrementalRefresh.batchDisableSuccess') },
                  { type: 'divider' },
                  { key: 'favSet', label: `${t('batchManage.sidebarBatchFavorite')} › ${t('batchManage.enable')}`, onClick: () => handleBatchOp(batchSetFavorite, 'incrementalRefresh.batchFavoriteSuccess') },
                  { key: 'favUnset', label: `${t('batchManage.sidebarBatchFavorite')} › ${t('batchManage.disable')}`, onClick: () => handleBatchOp(batchUnsetFavorite, 'incrementalRefresh.batchUnfavoriteSuccess') },
                  { type: 'divider' },
                  { key: 'finishSet', label: `${t('batchManage.sidebarBatchFinished')} › ${t('batchManage.enable')}`, onClick: () => handleBatchOp(batchSetSourceFinished, 'incrementalRefresh.batchFinishedSuccess') },
                  { key: 'finishUnset', label: `${t('batchManage.sidebarBatchFinished')} › ${t('batchManage.disable')}`, onClick: () => handleBatchOp(batchUnsetSourceFinished, 'incrementalRefresh.batchUnfinishedSuccess') },
                  { type: 'divider' },
                  { key: 'delete', label: `🗑️ ${t('batchManage.sidebarBatchDelete')}`, danger: true, disabled: selectedSourceIds.length === 0, onClick: () => { if (selectedSourceIds.length > 0) setDeleteModalOpen(true) } },
                ] }} trigger={['click']} disabled={operationLoading}>
                  <button className={`px-3.5 py-1 rounded-full text-xs font-medium border transition flex items-center gap-1 ${selectedSourceIds.length > 0 ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border-indigo-500/30' : 'border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200 hover:text-gray-700 dark:hover:text-gray-200'}`}>
                    {t('batchManage.sidebarBatchOps')} {selectedSourceIds.length > 0 && <span className="bg-indigo-500 text-white text-[10px] px-1.5 py-0.5 rounded-full leading-none">{selectedSourceIds.length}</span>} ▾
                  </button>
                </Dropdown>
            </div>
          </div>

          {/* why：表头移出滚动容器，固定在列表上方不随内容滚动，不再需要 sticky */}
          {!isMobile && (
            <div className="flex items-center px-5 py-2.5 mx-2 mt-2 text-[11px] uppercase tracking-wider text-gray-700 dark:text-gray-200 rounded-full border border-gray-200 dark:border-white/6 batch-manage-header">
              <div className="w-[30%] cursor-pointer hover:text-gray-700 dark:hover:text-gray-200 transition flex items-center gap-1" onClick={() => handleSortChange('title')}>
                {t('batchManage.colTitle')} <span className={`text-[10px] ${sortBy === 'title' ? 'text-indigo-600 dark:text-indigo-300' : 'opacity-40'}`}>{sortBy === 'title' ? (sortOrder === 'asc' ? '↑' : '↓') : '⇅'}</span>
              </div>
              <div className="w-[10%] text-center">{t('batchManage.colProgress')}</div>
              <div className="w-[10%] text-center">{t('batchManage.colMissing')}</div>
              <div className="w-[10%] text-center">{t('batchManage.colRefresh')}</div>
              <div className="w-[10%] text-center">{t('batchManage.colFavorite')}</div>
              <div className="w-[10%] text-center">{t('batchManage.colFinished')}</div>
              <div className="w-[10%] text-center">{t('batchManage.colSchedule')}</div>
              <div className="w-[10%] cursor-pointer hover:text-gray-700 dark:hover:text-gray-200 transition" onClick={() => handleSortChange('created')}>
                <div className="flex items-center gap-1">
                  <div className="flex flex-col leading-tight">
                    <span>{t('batchManage.colUpdatedLine1')}</span>
                    <span>{t('batchManage.colUpdatedLine2')}</span>
                  </div>
                  <div className="flex flex-col items-center text-[10px] leading-none gap-0.5">
                    <span className={sortBy === 'created' && sortOrder === 'asc' ? 'text-indigo-600 dark:text-indigo-300' : 'opacity-40'}>▲</span>
                    <span className={sortBy === 'created' && sortOrder === 'desc' ? 'text-indigo-600 dark:text-indigo-300' : 'opacity-40'}>▼</span>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* 表格 / 移动端卡片 */}
          {/* why：加 batch-scroll——滚动条默认隐藏，滚动时由 scrolling 类短暂显示 */}
          <div className={isMobile ? 'p-3 space-y-3 flex-1 overflow-y-auto batch-scroll' : 'overflow-y-auto overflow-x-hidden batch-scroll'} onScroll={handleListScroll} style={isMobile ? undefined : { maxHeight: 'calc(100vh - 380px)', minHeight: 300 }}>
            {loading ? (
              <div className="flex justify-center py-12"><Spin /></div>
            ) : animeGroups.length === 0 ? (
              <Empty className="py-12" description={t('incrementalRefresh.noData')} />
            ) : isMobile ? (
              /* ===== 移动端卡片视图 ===== */
              animeGroups.map(group => {
                const isMulti = group.sources.length > 1
                const s = group.sources[0]
                const selectedCount = group.sources.filter(x => selectedSourceIds.includes(x.sourceId)).length
                const groupSelected = selectedCount > 0
                const groupAllSelected = selectedCount === group.sources.length
                const latestTime = isMulti
                  ? (() => { const l = group.sources.filter(x => x.lastRefreshLatestEpisodeAt).sort((a, b) => new Date(b.lastRefreshLatestEpisodeAt) - new Date(a.lastRefreshLatestEpisodeAt))[0]; return l ? dayjs(l.lastRefreshLatestEpisodeAt).format('MM-DD HH:mm') : '—' })()
                  : s.lastRefreshLatestEpisodeAt ? dayjs(s.lastRefreshLatestEpisodeAt).format('MM-DD HH:mm') : '—'
                return (
                  // why：去掉内联 bg-white/dark:bg-[#1a1e2e]，交给 CSS batch-mobile-card 按主题控制
                  <div
                    key={isMulti ? group.animeId : s.sourceId}
                    onClick={() => toggleGroupSelection(group)}
                    className={`batch-mobile-card relative rounded-xl border p-3 transition cursor-pointer ${groupSelected ? 'ring-2 ring-inset shadow-sm' : 'border-gray-200 dark:border-white/6 hover:border-indigo-300/60 dark:hover:border-indigo-500/40'}`}
                    style={groupSelected ? {
                      backgroundColor: 'color-mix(in srgb, var(--color-primary) 15%, transparent)',
                      borderColor: 'color-mix(in srgb, var(--color-primary) 40%, transparent)',
                      '--tw-ring-color': 'color-mix(in srgb, var(--color-primary) 50%, transparent)',
                    } : undefined}
                  >
                    {groupSelected && (
                      <div className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full flex items-center justify-center shadow-sm z-10"
                        style={{ backgroundColor: 'var(--color-primary)' }}>
                        <span className="text-white text-[10px] font-bold">{groupAllSelected ? '✓' : selectedCount}</span>
                      </div>
                    )}
                    {/* 顶部：海报 + 信息 */}
                    <div className="flex items-start gap-2.5">
                      {getPoster(group) ? <img src={getPoster(group)} alt={group.animeTitle} className="w-10 h-14 rounded-md object-cover flex-shrink-0" /> : <div className="w-10 h-14 rounded-md bg-gray-200/10 dark:bg-white/6 flex-shrink-0" />}
                      <div className="min-w-0 flex-1">
                        <Tooltip title={group.animeTitle} placement="topLeft"><div className="font-semibold text-sm truncate cursor-default">{group.animeTitle}</div></Tooltip>
                        <div className="flex gap-1 mt-1 flex-wrap">
                          <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${group.animeType === 'movie' ? 'bg-purple-500/15 text-purple-700 dark:text-purple-300' : 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300'}`}>{group.animeType === 'movie' ? t('batchManage.typeMovie') : t('batchManage.typeTV')}</span>
                          {group.animeType !== 'movie' && <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-700 dark:text-cyan-300">{t('libraryGroup.seasonTag', { season: group.season })}</span>}
                          {isMulti && <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-700 dark:text-indigo-300">{t('batchManage.multiSource', { count: group.sources.length })}</span>}
                          {!isMulti && <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-gray-500/15 text-gray-700 dark:text-gray-200">{s.providerName}</span>}
                        </div>
                      </div>
                    </div>
                    {/* 底部：进度 + toggle + 更新时间 */}
                    <div className="flex items-center justify-between mt-2.5 pt-2 border-t border-gray-100 dark:border-white/3">
                      <span className="text-xs text-gray-700 dark:text-gray-200">{t('splitSource.episodeCountSuffix', { count: isMulti ? Math.max(...group.sources.map(x => x.episodeCount)) : s.episodeCount })}</span>
                      <div className="flex items-center gap-1.5" onClick={e => e.stopPropagation()}>
                        {isMulti ? (
                          <>
                            <MultiToggle sources={group.sources} field="incrementalRefreshEnabled" iconName="refresh" color="#16a34a" onToggle={handleToggleRefresh} />
                            <MultiToggle sources={group.sources} field="isFavorited" iconName="favorites-fill" color="#ca8a04" onToggle={handleToggleFavorite} />
                            <MultiToggle sources={group.sources} field="isFinished" iconName="wanjie1" color="#2563eb" onToggle={handleToggleFinished} />
                          </>
                        ) : (
                          <>
                            <ToggleBtn on={s.incrementalRefreshEnabled} onClick={() => handleToggleRefresh(s.sourceId)} iconName="refresh" color="#16a34a" />
                            <ToggleBtn on={s.isFavorited} onClick={() => handleToggleFavorite(s.sourceId)} iconName="favorites-fill" color="#ca8a04" />
                            <ToggleBtn on={s.isFinished} onClick={() => handleToggleFinished(s.sourceId)} iconName="wanjie1" color="#2563eb" />
                          </>
                        )}
                        <span className="text-[10px] text-gray-700 dark:text-gray-200 ml-1">{latestTime}</span>
                      </div>
                    </div>
                  </div>
                )
              })
            ) : (
              /* ===== 桌面端卡片列表视图 ===== */
              <>
                {/* 卡片行列表（表头已移出滚动容器，见上方 !isMobile 块） */}
                {/* why：加 batch-rows-container 钩子，壁纸主题下通过 CSS 消掉间隔行白底 */}
                <div className="batch-rows-container p-2 divide-y divide-gray-200/70 dark:divide-white/8">
                  {animeGroups.map((group, idx) => {
                    const isMulti = group.sources.length > 1
                    const s = group.sources[0]
                    const isSelected = isMulti
                      ? group.sources.some(x => selectedSourceIds.includes(x.sourceId))
                      : selectedSourceIds.includes(s.sourceId)
                    const latestTime = isMulti
                      ? (() => { const l = group.sources.filter(x => x.lastRefreshLatestEpisodeAt).sort((a, b) => new Date(b.lastRefreshLatestEpisodeAt) - new Date(a.lastRefreshLatestEpisodeAt))[0]; return l ? dayjs(l.lastRefreshLatestEpisodeAt).format('MM-DD HH:mm') : '—' })()
                      : s.lastRefreshLatestEpisodeAt ? dayjs(s.lastRefreshLatestEpisodeAt).format('MM-DD HH:mm') : '—'
                    return (
                      <div
                        key={isMulti ? group.animeId : s.sourceId}
                        onClick={() => toggleGroupSelection(group)}
                        className={`relative flex items-center px-5 py-3 rounded-xl cursor-pointer transition-all select-none ${
                          isSelected
                            ? 'ring-2 ring-inset shadow-sm'
                            : idx % 2 === 1
                              ? 'bg-gray-50/60 dark:bg-white/[0.02] hover:bg-gray-100/70 dark:hover:bg-white/[0.04]'
                              : 'hover:bg-gray-50 dark:hover:bg-white/3'
                        }`}
                        style={isSelected ? {
                          backgroundColor: 'color-mix(in srgb, var(--color-primary) 15%, transparent)',
                          '--tw-ring-color': 'color-mix(in srgb, var(--color-primary) 50%, transparent)',
                        } : undefined}
                      >
                        {/* 选中打钩 */}
                        {isSelected && (
                          <div className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full flex items-center justify-center shadow-sm z-10"
                            style={{ backgroundColor: 'var(--color-primary)' }}>
                            <span className="text-white text-[10px] font-bold">✓</span>
                          </div>
                        )}
                        {/* 作品 */}
                        <div className="w-[30%] min-w-0 pr-3">
                          <div className="flex items-center gap-3">
                            {getPoster(group)
                              ? <img src={getPoster(group)} alt={group.animeTitle} className="w-11 h-[60px] rounded-lg object-cover flex-shrink-0" />
                              : <div className="w-11 h-[60px] rounded-lg bg-gray-200/10 dark:bg-white/6 flex-shrink-0" />}
                            <div className="min-w-0 flex-1">
                              <Tooltip title={group.animeTitle} placement="topLeft">
                                <div className="font-semibold text-sm truncate">{group.animeTitle}</div>
                              </Tooltip>
                              <div className="flex gap-1 mt-0.5 flex-wrap">
                                <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded-md ${group.animeType === 'movie' ? 'bg-purple-500/15 text-purple-700 dark:text-purple-300' : 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300'}`}>
                                  {group.animeType === 'movie' ? t('batchManage.typeMovie') : t('batchManage.typeTV')}
                                </span>
                                {group.animeType !== 'movie' && <span className="text-[10px] font-bold px-1.5 py-0.5 rounded-md bg-cyan-500/15 text-cyan-700 dark:text-cyan-300">{t('libraryGroup.seasonTag', { season: group.season })}</span>}
                                {isMulti
                                  ? <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded-md bg-indigo-500/15 text-indigo-700 dark:text-indigo-300">{t('batchManage.multiSource', { count: group.sources.length })}</span>
                                  : <span className="text-[10px] font-medium px-1.5 py-0.5 rounded-md bg-gray-500/15 text-gray-700 dark:text-gray-200">{s.providerName}</span>}
                              </div>
                            </div>
                          </div>
                        </div>
                        {/* 进度 */}
                        <div className="w-[10%] text-center text-sm font-medium text-gray-800 dark:text-gray-100 whitespace-nowrap">
                          {t('splitSource.episodeCountSuffix', { count: isMulti ? Math.max(...group.sources.map(x => x.episodeCount)) : s.episodeCount })}
                        </div>
                        {/* 缺失 */}
                        <div className="w-[10%] text-center text-sm text-gray-700 dark:text-gray-200">{t('batchManage.noMissing')}</div>
                        {/* 三个 Toggle，阻止冒泡避免触发行选中 */}
                        <div className="w-[10%] flex justify-center" onClick={e => e.stopPropagation()}>
                          {isMulti
                            ? <MultiToggle sources={group.sources} field="incrementalRefreshEnabled" iconName="refresh" color="#16a34a" onToggle={handleToggleRefresh} />
                            : <ToggleBtn on={s.incrementalRefreshEnabled} onClick={() => handleToggleRefresh(s.sourceId)} iconName="refresh" color="#16a34a" />}
                        </div>
                        <div className="w-[10%] flex justify-center" onClick={e => e.stopPropagation()}>
                          {isMulti
                            ? <MultiToggle sources={group.sources} field="isFavorited" iconName="favorites-fill" color="#ca8a04" onToggle={handleToggleFavorite} />
                            : <ToggleBtn on={s.isFavorited} onClick={() => handleToggleFavorite(s.sourceId)} iconName="favorites-fill" color="#ca8a04" />}
                        </div>
                        <div className="w-[10%] flex justify-center" onClick={e => e.stopPropagation()}>
                          {isMulti
                            ? <MultiToggle sources={group.sources} field="isFinished" iconName="wanjie1" color="#2563eb" onToggle={handleToggleFinished} />
                            : <ToggleBtn on={s.isFinished} onClick={() => handleToggleFinished(s.sourceId)} iconName="wanjie1" color="#2563eb" />}
                        </div>
                        {/* 调度绑定 */}
                        <div className="w-[10%] flex justify-center" onClick={e => e.stopPropagation()}>
                          <button
                            onClick={(e) => handleOpenBindingModal(e, s.sourceId)}
                            className="px-2 py-1 rounded-lg text-xs font-medium border transition flex items-center gap-1 hover:bg-gray-100 dark:hover:bg-white/6 border-gray-200 dark:border-white/6 text-gray-700 dark:text-gray-200"
                          >
                            {(sourceBindings[s.sourceId] || []).length > 0
                              ? <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 font-bold">{t('batchManage.dedicatedSchedule', { count: (sourceBindings[s.sourceId] || []).length })}</span>
                              : <span className="text-[10px] text-gray-400 dark:text-gray-500">{t('batchManage.globalSchedule')}</span>}
                          </button>
                        </div>
                        {/* 最近更新 */}
                        <div className="w-[10%] text-sm text-gray-800 dark:text-gray-100 whitespace-nowrap">
                          {latestTime}
                          {!isMulti && s.incrementalRefreshEnabled && s.incrementalRefreshFailures > 0 && (
                            <><br /><span className="text-[10px] px-1.5 py-0.5 rounded-md bg-red-500/15 text-red-700 dark:text-red-300">{t('incrementalRefresh.failureCount', { failures: s.incrementalRefreshFailures, max: stats.maxFailures })}</span></>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </>
            )}
          </div>

          {/* 分页 */}
          {stats.total > pageSize && (
            <div className="px-4 sm:px-5 py-3 border-t border-gray-200 dark:border-white/6 flex flex-col sm:flex-row items-center justify-between gap-2 text-xs text-gray-700 dark:text-gray-200">
              <span>{t('incrementalRefresh.totalSources', { count: stats.totalSources })} · {t('incrementalRefresh.selectedCount', { count: selectedSourceIds.length })}</span>
              <div className="flex items-center gap-2">
                <Pagination current={page} pageSize={pageSize} total={stats.total} onChange={handlePageChange} showSizeChanger={false} size="small" simple={isMobile} />
                {!isMobile && <Dropdown menu={{ items: [10, 20, 50, 100].map(n => ({ key: String(n), label: t('incrementalRefresh.perPage', { size: n }) })), selectedKeys: [String(pageSize)], onClick: ({ key }) => handlePageSizeChange(Number(key)) }} trigger={['click']}>
                  <Button size="small">{t('incrementalRefresh.perPage', { size: pageSize })} <DownOutlined /></Button>
                </Dropdown>}
              </div>
            </div>
          )}
        </div>
      </div>
      </div>

      {/* why：选中后在底部浮出操作条，批量操作不再藏在下拉菜单里 */}
      {selectedSourceIds.length > 0 && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-50 max-w-[95vw]">
          <Card size="small" className="shadow-2xl" styles={{ body: { padding: '8px 12px' } }}>
            <div className="flex items-center gap-2 flex-wrap justify-center">
              <span className="text-sm font-semibold mr-1">{t('incrementalRefresh.selectedCount', { count: selectedSourceIds.length })}</span>
              {[
                { key: 'refresh', label: t('batchManage.sidebarBatchRefresh'), on: d => batchToggleIncrementalRefresh({ ...d, enabled: true }), off: d => batchToggleIncrementalRefresh({ ...d, enabled: false }), onMsg: 'incrementalRefresh.batchEnableSuccess', offMsg: 'incrementalRefresh.batchDisableSuccess' },
                { key: 'fav', label: t('batchManage.sidebarBatchFavorite'), on: batchSetFavorite, off: batchUnsetFavorite, onMsg: 'incrementalRefresh.batchFavoriteSuccess', offMsg: 'incrementalRefresh.batchUnfavoriteSuccess' },
                { key: 'finish', label: t('batchManage.sidebarBatchFinished'), on: batchSetSourceFinished, off: batchUnsetSourceFinished, onMsg: 'incrementalRefresh.batchFinishedSuccess', offMsg: 'incrementalRefresh.batchUnfinishedSuccess' },
              ].map(op => (
                <Space.Compact key={op.key} size="small">
                  <Button disabled={operationLoading} onClick={() => handleBatchOp(op.on, op.onMsg)}>{op.label} · {t('batchManage.enable')}</Button>
                  <Button disabled={operationLoading} onClick={() => handleBatchOp(op.off, op.offMsg)}>{t('batchManage.disable')}</Button>
                </Space.Compact>
              ))}
              <Button size="small" danger disabled={operationLoading} onClick={() => setDeleteModalOpen(true)}>{t('batchManage.sidebarBatchDelete')}</Button>
              <Button size="small" type="text" onClick={handleDeselectAll}>{t('batchManage.sidebarDeselectAll')}</Button>
            </div>
          </Card>
        </div>
      )}

      {/* 删除确认弹窗 */}
      <Modal title={t('incrementalRefresh.deleteConfirmTitle')} open={deleteModalOpen}
        onCancel={() => { setDeleteModalOpen(false); setDeleteFiles(true) }} onOk={handleBatchDelete}
        okText={t('incrementalRefresh.confirmDelete')} cancelText={t('common.cancel')}
        okButtonProps={{ danger: true, loading: operationLoading }}>
        <div className="py-4">
          <p className="mb-4" dangerouslySetInnerHTML={{ __html: t('incrementalRefresh.deleteConfirmContent', { count: `<strong>${selectedSourceIds.length}</strong>` }) }} />
          <p className="mb-2 text-red-500">{t('episodePage.deleteLockWarning')}</p>
          <Checkbox checked={deleteFiles} onChange={e => setDeleteFiles(e.target.checked)}>{t('incrementalRefresh.deleteFilesToo')}</Checkbox>
          <p className="text-gray-500 text-sm mt-2">{deleteFiles ? t('incrementalRefresh.deleteWithFiles') : t('incrementalRefresh.deleteRecordOnly')}</p>
        </div>
      </Modal>

      {/* 调度绑定弹窗 */}
      <BindingModal
        sourceId={bindingModalSourceId}
        sourceBindings={sourceBindings}
        scheduledTasks={scheduledTasks}
        bindingModalLoading={bindingModalLoading}
        onToggle={handleToggleBinding}
        onTaskCreated={handleTaskCreated}
        onClose={() => setBindingModalSourceId(null)}
      />
    </div>
  )
}


// ---- Sub-components ----
const ToggleBtn = ({ on, onClick, iconName, color }) => (
  <button
    onClick={onClick}
    className={`h-7 px-2 rounded-full flex items-center justify-center gap-1 transition-all cursor-pointer text-xs font-medium ${
      on
        ? 'shadow-sm'
        : 'border border-gray-400 dark:border-gray-500 text-gray-500 dark:text-gray-400 hover:border-gray-600 dark:hover:border-gray-300'
    }`}
    style={on ? {
      // why：开启态用实心色块+白色图标，与关闭态的灰色描边一眼可分
      backgroundColor: color,
      color: '#fff',
    } : undefined}
  >
    <MyIcon icon={iconName} size={13} color={on ? '#fff' : undefined} />
  </button>
)

const MultiToggle = ({ sources, field, iconName, color, onToggle }) => {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  const anyOn = sources.some(s => s[field])

  useEffect(() => {
    const handler = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }
    if (open) document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open])

  return (
    <div className="relative inline-block" ref={ref}>
      <button
        className={`h-7 px-2 rounded-full flex items-center gap-1 transition-all cursor-pointer text-xs font-medium ${
          anyOn
            ? 'shadow-sm'
            : 'border border-gray-400 dark:border-gray-500 text-gray-500 dark:text-gray-400 hover:border-gray-600 dark:hover:border-gray-300'
        }`}
        style={anyOn ? {
          backgroundColor: color,
          color: '#fff',
        } : undefined}
        onClick={() => setOpen(!open)}
      ><MyIcon icon={iconName} size={13} color={anyOn ? '#fff' : undefined} /> <span className="text-[9px] opacity-80">▾</span></button>
      {open && (
        <div className="batch-multitoggle-dropdown absolute top-full mt-1 left-1/2 -translate-x-1/2 bg-white dark:bg-[#1a1e2e] border border-gray-200 dark:border-white/6 rounded-xl p-1.5 shadow-xl z-20 min-w-[140px]">
          {sources.map(s => (
            <div key={s.sourceId} className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg hover:bg-gray-100 dark:hover:bg-white/3 text-xs">
              <span className="font-medium text-gray-800 dark:text-gray-100">{s.providerName}</span>
              <ToggleBtn on={s[field]} onClick={() => onToggle(s.sourceId)} iconName={iconName} color={color} />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}


// 调度绑定弹窗组件
// 展示该数据源当前绑定了哪些定时任务，支持添加/解除绑定、新建专属任务
const BindingModal = ({ sourceId, sourceBindings, scheduledTasks: taskList, bindingModalLoading, onToggle, onTaskCreated, onClose }) => {
  const { t } = useTranslation()
  const [showCreateForm, setShowCreateForm] = useState(false)
  const [creating, setCreating] = useState(false)
  const [createForm, setCreateForm] = useState({ name: '', jobType: 'incrementalRefresh', cronExpression: '0 4 * * *' })

  if (!sourceId) return null
  const boundTaskIds = new Set(sourceBindings[sourceId] || [])
  const compatibleTasks = (taskList || []).filter(task =>
    task.jobType === 'incrementalRefresh' || task.jobType === 'refreshLatestEpisode'
  )
  const jobTypeLabel = (jobType) => {
    if (jobType === 'incrementalRefresh') return t('batchManage.jobTypeRefresh')
    if (jobType === 'refreshLatestEpisode') return t('batchManage.jobTypeDanmaku')
    return jobType
  }

  // 新建专属任务并自动绑定当前源
  const handleCreateTask = async () => {
    if (!createForm.name.trim() || !createForm.cronExpression.trim()) return
    setCreating(true)
    try {
      const res = await addScheduledTask({
        name: createForm.name.trim(),
        jobType: createForm.jobType,
        cronExpression: createForm.cronExpression.trim(),
        isEnabled: true,
        taskConfig: {},
      })
      const newTaskId = res?.data?.taskId || res?.data?.id
      if (onTaskCreated) await onTaskCreated(newTaskId)
      setShowCreateForm(false)
      setCreateForm({ name: '', jobType: 'incrementalRefresh', cronExpression: '0 4 * * *' })
    } catch (e) {
      // 错误由父组件处理
    } finally {
      setCreating(false)
    }
  }

  return (
    <Modal
      open
      onCancel={onClose}
      onOk={onClose}
      title={<span className="text-sm font-semibold">{t('batchManage.bindingModalTitle')}</span>}
      footer={[
        <button key="ok" onClick={onClose} className="px-4 py-1.5 rounded-lg text-xs font-medium border border-gray-200 dark:border-white/6 hover:bg-gray-100 dark:hover:bg-white/6 transition">
          {t('batchManage.close')}
        </button>
      ]}
      width={460}
    >
      {bindingModalLoading ? (
        <div className="flex justify-center py-8"><Spin /></div>
      ) : (
        <div className="space-y-2 mt-2">
          {/* 任务列表 */}
          {compatibleTasks.length === 0 && !showCreateForm ? (
            <Empty description={t('batchManage.noScheduledTasks')} />
          ) : (
            compatibleTasks.map(task => {
              const isBound = boundTaskIds.has(task.taskId)
              // 解析 cron 表达式显示下次运行时间（简单描述）
              const nextRunHint = task.nextRunTime
                ? dayjs(task.nextRunTime).format('MM-DD HH:mm')
                : null
              return (
                <div key={task.taskId} className={`flex items-center justify-between gap-3 px-3 py-2.5 rounded-xl border transition ${isBound ? 'border-indigo-500/40 bg-indigo-500/5' : 'border-gray-200 dark:border-white/6'}`}>
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-sm text-gray-800 dark:text-gray-100 truncate">{task.name}</div>
                    <div className="flex items-center flex-wrap gap-1.5 mt-0.5">
                      <span className={`text-[10px] px-1.5 py-0.5 rounded-md ${task.jobType === 'incrementalRefresh' ? 'bg-green-500/15 text-green-700 dark:text-green-300' : 'bg-blue-500/15 text-blue-700 dark:text-blue-300'}`}>
                        {jobTypeLabel(task.jobType)}
                      </span>
                      <span className="text-[10px] text-gray-500 dark:text-gray-400 font-mono">{task.cronExpression}</span>
                      {nextRunHint && (
                        <span className="text-[10px] text-gray-400 dark:text-gray-500">{t('batchManage.nextRun')} {nextRunHint}</span>
                      )}
                      {!task.isEnabled && <span className="text-[10px] px-1.5 py-0.5 rounded-md bg-red-500/15 text-red-700 dark:text-red-300">{t('batchManage.disabled')}</span>}
                    </div>
                  </div>
                  <ToggleBtn
                    on={isBound}
                    onClick={() => onToggle(task.taskId, sourceId, isBound)}
                    iconName={isBound ? 'wanjie1' : 'add'}
                    color="#6366f1"
                  />
                </div>
              )
            })
          )}

          {/* 新建专属任务表单 */}
          {showCreateForm ? (
            <div className="border border-dashed border-indigo-400/50 bg-indigo-500/3 dark:bg-indigo-500/5 rounded-xl px-3 py-3 space-y-2 mt-2">
              <div className="text-xs font-medium text-indigo-700 dark:text-indigo-300 mb-1">{t('batchManage.createTaskTitle')}</div>
              {/* 任务名称 */}
              <div>
                <div className="text-[11px] text-gray-500 dark:text-gray-400 mb-0.5">{t('batchManage.taskNameLabel')}</div>
                <input
                  value={createForm.name}
                  onChange={e => setCreateForm(f => ({ ...f, name: e.target.value }))}
                  placeholder={t('batchManage.taskNamePlaceholder')}
                  className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-gray-200 dark:border-white/10 bg-white dark:bg-white/5 text-gray-800 dark:text-gray-100 outline-none focus:border-indigo-400"
                />
              </div>
              {/* 任务类型 */}
              <div>
                <div className="text-[11px] text-gray-500 dark:text-gray-400 mb-0.5">{t('batchManage.taskTypeLabel')}</div>
                <div className="flex gap-2">
                  {['incrementalRefresh', 'refreshLatestEpisode'].map(type => (
                    <button
                      key={type}
                      onClick={() => setCreateForm(f => ({ ...f, jobType: type }))}
                      className={`px-2.5 py-1 text-[10px] rounded-lg border transition ${createForm.jobType === type ? 'border-indigo-400 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300' : 'border-gray-200 dark:border-white/10 text-gray-500'}`}
                    >
                      {jobTypeLabel(type)}
                    </button>
                  ))}
                </div>
              </div>
              {/* Cron 表达式 */}
              <div>
                <div className="text-[11px] text-gray-500 dark:text-gray-400 mb-0.5">{t('batchManage.cronLabel')}</div>
                <input
                  value={createForm.cronExpression}
                  onChange={e => setCreateForm(f => ({ ...f, cronExpression: e.target.value }))}
                  placeholder="0 4 * * *"
                  className="w-full px-2.5 py-1.5 text-xs font-mono rounded-lg border border-gray-200 dark:border-white/10 bg-white dark:bg-white/5 text-gray-800 dark:text-gray-100 outline-none focus:border-indigo-400"
                />
              </div>
              {/* 操作按钮 */}
              <div className="flex gap-2 pt-1">
                <button
                  onClick={handleCreateTask}
                  disabled={creating || !createForm.name.trim()}
                  className="flex-1 py-1.5 text-xs font-medium rounded-lg bg-indigo-500 hover:bg-indigo-600 text-white transition disabled:opacity-50"
                >
                  {creating ? t('batchManage.creating') : t('batchManage.createAndBind')}
                </button>
                <button
                  onClick={() => setShowCreateForm(false)}
                  className="px-3 py-1.5 text-xs rounded-lg border border-gray-200 dark:border-white/10 text-gray-500 hover:bg-gray-100 dark:hover:bg-white/5 transition"
                >
                  {t('batchManage.cancelCreate')}
                </button>
              </div>
            </div>
          ) : (
            /* 新建按钮 */
            <button
              onClick={() => setShowCreateForm(true)}
              className="w-full mt-1 py-2 text-xs rounded-xl border border-dashed border-gray-300 dark:border-white/10 text-gray-400 dark:text-gray-500 hover:border-indigo-400 hover:text-indigo-600 dark:hover:text-indigo-400 transition flex items-center justify-center gap-1"
            >
              <span className="text-base leading-none">+</span> {t('batchManage.addDedicatedTask')}
            </button>
          )}
        </div>
      )}
    </Modal>
  )
}

