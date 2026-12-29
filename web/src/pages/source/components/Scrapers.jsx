import {
  Button,
  Card,
  Alert,
  Checkbox,
  Dropdown,
  Form,
  Input,
  InputNumber,
  List,
  Modal,
  Popover,
  Select,
  Slider,
  Spin,
  Switch,
  Space,
  Tag,
  Tooltip,
  Upload,
  Typography,
  Progress,
} from 'antd'
import { useEffect, useState, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import Cookies from 'js-cookie'
import { fetchEventSource } from '@microsoft/fetch-event-source'
import {
  biliLogout,
  getbiliLoginQrcode,
  getbiliUserinfo,
  executeScraperAction,
  getScrapers,
  getSingleScraper,
  pollBiliLogin,
  setScrapers,
  setSingleScraper,
  getResourceRepo,
  getRepoRefs,
  saveResourceRepo,
  getScraperVersions,
  getScraperLoadCheck,
  backupScrapers,
  restoreScrapers,
  reloadScrapers,
  uploadScraperPackage,
  deleteScraperBackup,
  deleteCurrentScrapers,
  deleteAllScrapers,
  getScraperAutoUpdate,
  saveScraperAutoUpdate,
  getScraperFullReplace,
  saveScraperFullReplace,
  getScraperDefaultBlacklist,
  getCommonBlacklist,
  startScraperDownload,
  cancelScraperDownload,
  generateRegex,
} from '../../../apis'
import { MyIcon } from '@/components/MyIcon'
import {
  closestCorners,
  DndContext,
  MouseSensor,
  TouchSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core'
import {
  SortableContext,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'

import {
  CloudOutlined,
  DesktopOutlined,
  KeyOutlined,
  LockOutlined,
  QuestionCircleOutlined,
  RobotOutlined,
  ExclamationCircleFilled,
} from '@ant-design/icons'

import ReactMarkdown from 'react-markdown'
import { QRCodeCanvas } from 'qrcode.react'
import { useAtomValue } from 'jotai'
import { isMobileAtom } from '../../../../store'
import { useModal } from '../../../ModalContext'
import { useMessage } from '../../../MessageContext'

const SortableItem = ({
  item,
  biliUserinfo,
  index,
  handleChangeStatus,
  handleConfig,
}) => {
  const { t } = useTranslation()
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({
    id: item.providerName, // 使用 providerName 作为唯一ID
    data: {
      item,
      index,
    },
  })

  const isMobile = useAtomValue(isMobileAtom)

  // 只保留必要的样式，移除会阻止滚动的touchAction
  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
    ...(isDragging && { cursor: 'grabbing' }),
  }

  return (
    <List.Item ref={setNodeRef} style={style} className="!border-0 !p-0 mb-3" data-scraper-provider={item.providerName}>
      <div
        {...attributes}
        {...listeners}
        // why: 加 scraper-sortable-item 类名，让壁纸/毛玻璃主题可用 !important 覆盖 inline style 实色背景（与 Metadata 页 metadata-sortable-item 同一方案）
        className={`scraper-sortable-item w-full rounded-xl border transition-all hover:shadow-md ${isMobile ? 'p-3' : 'px-4 py-3'} flex ${isMobile ? 'gap-2' : 'items-center justify-between'}`}
        style={{ background: 'var(--color-card)', borderColor: 'var(--color-border)', cursor: isDragging ? 'grabbing' : 'grab' }}
      >
        {/* 左侧添加拖拽手柄 */}
        <div className="flex items-center gap-2">
          {/* 将attributes移到拖拽图标容器上，确保只有拖拽图标可触发拖拽 */}
          <div style={{ cursor: 'grab' }}>
            <MyIcon icon="drag" size={24} />
          </div>
          <div>{item.displayName || item.providerName}</div>
        </div>
        <div
          className={`flex ${isMobile ? 'ml-auto' : 'items-center justify-around'} gap-4`}
          onPointerDown={e => e.stopPropagation()}
          onMouseDown={e => e.stopPropagation()}
          onTouchStart={e => e.stopPropagation()}
        >
          {item.providerName === 'bilibili' && (
            <div className={`flex ${isMobile ? 'items-center gap-2' : ''} ${isMobile ? 'text-center' : ''}`}>
              {/* why：登录态行内只保留头像，账号详情改为点击头像后的 Popover 气泡展示，
                  避免长用户名挤占源条目行的操作区 */}
              {biliUserinfo.isLogin ? (
                <Popover
                  trigger="click"
                  placement="bottom"
                  content={
                    <div className="flex flex-col items-center gap-3 p-1" style={{ minWidth: 180 }}>
                      {/* why：大头像居中展示，bilibili 粉色光环增加品牌感 */}
                      <img
                        className="w-16 h-16 rounded-full"
                        style={{ boxShadow: "0 0 0 3px rgba(251,114,153,0.4)" }}
                        src={biliUserinfo.face}
                      />
                      {/* 昵称 */}
                      <span className="font-semibold text-sm">{biliUserinfo.uname}</span>
                      {/* why：大会员标识，年度用粉色区分月度蓝色 */}
                      {biliUserinfo.vipStatus === 1 && (
                        <Tag
                          color={biliUserinfo.vipType === 2 ? "#fb7299" : "#2db7f5"}
                          style={{ margin: 0, fontSize: 11 }}
                        >
                          {biliUserinfo.vipType === 2 ? t("scrapers.annualVip") : t("scrapers.vip")}
                        </Tag>
                      )}
                      {/* why：等级用 bilibili 惯例色：6红/4黄/2蓝/其他灰 */}
                      {biliUserinfo.level != null && (
                        <span
                          className="px-2 py-0.5 rounded-full text-white font-bold text-xs"
                          style={{
                            background:
                              biliUserinfo.level >= 6 ? "#f85959"
                              : biliUserinfo.level >= 4 ? "#ffc034"
                              : biliUserinfo.level >= 2 ? "#7ec0d9"
                              : "#aaa",
                          }}
                        >
                          LV {biliUserinfo.level}
                        </span>
                      )}
                      {/* 大会员到期日，后端返回毫秒时间戳 */}
                      {biliUserinfo.vipStatus === 1 && biliUserinfo.vipDueDate > 0 && (
                        <span className="text-xs opacity-50">
                          {t("scrapers.vipDue")} {new Date(biliUserinfo.vipDueDate).toLocaleDateString()}
                        </span>
                      )}
                    </div>
                  }
                >
                  {/* why：stopPropagation 防止点击头像时触发行容器的拖拽/点击事件 */}
                  <img
                    className="w-6 h-6 rounded-full cursor-pointer"
                    src={biliUserinfo.face}
                    onClick={e => e.stopPropagation()}
                  />
                </Popover>
              ) : (
                <span className="opacity-50 text-sm">{t('scrapers.notLoggedIn')}</span>
              )}
            </div>
          )}
          <div className={`flex ${isMobile ? 'justify-between items-center' : 'items-center justify-around'} gap-4`}>
            <div onClick={handleConfig} className="cursor-pointer">
              <MyIcon icon="setting" size={24} />
            </div>
            {item.useProxy && (
              <Tooltip title={t('scrapers.proxyEnabled')}>
                <span className="text-blue-500"><MyIcon icon="wangluodaili" size={18} /></span>
              </Tooltip>
            )}
            {item.logRawResponses && (
              <Tooltip title={t('scrapers.rawResponseEnabled')}>
                <span className="text-orange-400"><MyIcon icon="rizhi" size={18} /></span>
              </Tooltip>
            )}
            {item.version && (
              <Tag color="blue">{item.version}</Tag>
            )}
            <Switch
              checked={item.isEnabled}
              checkedChildren={t('scrapers.enabled')}
              unCheckedChildren={t('scrapers.notEnabled')}
              onChange={handleChangeStatus}
            />
          </div>
        </div>
      </div>
    </List.Item>
  )
}

export const Scrapers = () => {
  const { t } = useTranslation()
  const [loading, setLoading] = useState(false)
  const [list, setList] = useState([])
  const [, setActiveItem] = useState(null)
  const eventSourceRef = useRef(null)
  // 设置窗口
  const [open, setOpen] = useState(false)
  // 设置类型
  const [setname, setSetname] = useState('')
  const [confirmLoading, setConfirmLoading] = useState(false)
  const [form] = Form.useForm()

  const isMobile = useAtomValue(isMobileAtom)

  // bili 相关
  const [biliQrcode, setBiliQrcode] = useState({})
  const [biliQrcodeStatus, setBiliQrcodeStatus] = useState('')
  const [biliQrcodeLoading, setBiliQrcodeLoading] = useState(false)
  const [biliUserinfo, setBiliUserinfo] = useState({})
  const [biliLoginOpen, setBiliLoginOpen] = useState(false)
  const [biliQrcodeChecked, setBiliQrcodeChecked] = useState(false)
  /** 扫码登录轮训 */
  const timer = useRef(0)

  const [showDisclaimerModal, setShowDisclaimerModal] = useState(false)
  // 填充默认黑名单加载状态
  const [loadingDefaultBlacklist, setLoadingDefaultBlacklist] = useState(false)
  const [loadingCommonBlacklist, setLoadingCommonBlacklist] = useState(false)
  const [aiRegexModalOpen, setAiRegexModalOpen] = useState(false)
  const [aiRegexDesc, setAiRegexDesc] = useState('')
  const [aiRegexLoading, setAiRegexLoading] = useState(false)
  const [aiRegexResult, setAiRegexResult] = useState('')

  // 资源仓库相关
  const [resourceRepoUrl, setResourceRepoUrl] = useState('')
  const [loadingResources, setLoadingResources] = useState(false)
  const [versionInfo, setVersionInfo] = useState({
    localVersion: 'unknown',
    remoteVersion: null,
    officialVersion: null,
    hasUpdate: false,
    localChangelog: null,
    remoteChangelog: null,
    officialChangelog: null
  })
  const [loadingVersions, setLoadingVersions] = useState(false)
  const [changelogModal, setChangelogModal] = useState({ open: false, title: '', content: '' })
  const [uploadingPackage, setUploadingPackage] = useState(false)


  // 自动更新相关
  const [autoUpdateEnabled, setAutoUpdateEnabled] = useState(false)
  const [autoUpdateLoading, setAutoUpdateLoading] = useState(false)

  // 全量替换相关
  const [fullReplaceEnabled, setFullReplaceEnabled] = useState(false)
  const [fullReplaceLoading, setFullReplaceLoading] = useState(false)

  // 加载兼容性校验：运行时哪些源被跳过（来自 /load-check）
  const [loadCheck, setLoadCheck] = useState({ ok: true, globalSkip: null, skipped: {} })
  // 下载/上传时版本校验失败的消息（不影响 DB，用感叹号弹框展示）
  const [checkFailureMsg, setCheckFailureMsg] = useState(null)
  // 用户点击"已知晓"后隐藏感叹号，getInfo 重置
  const [checkDismissed, setCheckDismissed] = useState(false)
  const [checkModalOpen, setCheckModalOpen] = useState(false)

  // 分支选择相关
  const [selectedBranch, setSelectedBranch] = useState('main')
  const [repoRefs, setRepoRefs] = useState({ branches: [], tags: [], minServerVersion: null })
  const [refsLoading, setRefsLoading] = useState(false)

  // 当前配置中的源的字段顺序和元数据（用于动态渲染）
  const [currentFieldOrder, setCurrentFieldOrder] = useState([])
  const [currentCustomFieldsMeta, setCurrentCustomFieldsMeta] = useState({})
  // 基础字段配置（含 hidden 标记，控制基础开关是否渲染）
  const [currentBaseFieldsConfig, setCurrentBaseFieldsConfig] = useState({})

  // 下载进度相关
  const [downloadProgress, setDownloadProgress] = useState({
    visible: false,
    current: 0,
    total: 0,
    progress: 0,
    message: '',
    scraper: '',
    isRestarting: false  // 是否正在等待重启
  })
  const currentDownloadTaskId = useRef(null)  // 当前下载任务 ID


  const modalApi = useModal()
  const messageApi = useMessage()

  const sensors = useSensors(
    useSensor(MouseSensor, {
      activationConstraint: {
        distance: 5,
      },
    }),
    useSensor(TouchSensor, {
      activationConstraint: {
        distance: 8,
        delay: 100,
      },
    })
  )

  useEffect(() => {
    getInfo()
    loadResourceRepoConfig()
    loadAutoUpdateConfig()
    loadFullReplaceConfig()

    // 建立 SSE 日志流, 根据相关事件自动刷新版本信息
    const token = Cookies.get('danmu_token')
    if (token) {
      const abortController = new AbortController()
      eventSourceRef.current = abortController

      fetchEventSource('/api/ui/logs/stream', {
        signal: abortController.signal,
        headers: {
          Authorization: `Bearer ${token}`,
        },
        onopen: async response => {
          if (!response.ok) {
            throw new Error(`连接失败: ${response.status}`)
          }
        },
        onmessage: event => {
          const data = event.data || ''
          if (!data) return

          // 监听与弹幕源加载/重载/还原相关的日志, 自动刷新版本信息
          if (
            data.includes('弹幕源') &&
            (data.includes('成功加载了') || data.includes('成功重载了') || data.includes('成功从备份重载了'))
          ) {
            loadVersionInfo()
          }
        },
        onerror: error => {
          console.error('版本信息 SSE 连接错误:', error)
          throw error
        },
      }).catch(error => {
        if (error.name !== 'AbortError') {
          console.error('版本信息 SSE 流错误:', error)
        }
      })
    } else {
      console.warn('未找到 danmu_token, 跳过版本信息 SSE 监听')
    }

    // 清理函数:组件卸载时关闭SSE连接
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.abort()
        eventSourceRef.current = null
      }
      // 同时取消下载任务
      if (currentDownloadTaskId.current) {
        cancelScraperDownload(currentDownloadTaskId.current).catch(() => {})
        currentDownloadTaskId.current = null
      }
    }
    // why: 此 Effect 只负责组件挂载时初始化并建立唯一 SSE；加入动态函数依赖会重复连接。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])


  const getInfo = async () => {
    let scraperList = []
    try {
      setLoading(true)
      const res1 = await getScrapers()
      scraperList = res1.data ?? []
      setList(scraperList)
    } catch (error) {
      console.error('加载弹幕源列表失败:', error)
    } finally {
      setLoading(false)
    }

    // 加载兼容性校验：单独接口，不影响列表数据
    try {
      const checkRes = await getScraperLoadCheck()
      const newCheck = checkRes.data ?? { ok: true, globalSkip: null, skipped: {} }
      setLoadCheck(newCheck)
      // getInfo 刷新后若仍有问题重置 dismissed，让图标重新出现
      if (!newCheck.ok) setCheckDismissed(false)
    } catch {
      // 校验失败不阻断主流程，保持上次状态
    }

    // bilibili 登录状态：仅当 bilibili 搜索源存在时才请求，避免无意义的报错
    const hasBilibili = scraperList.some(s => s.providerName === 'bilibili')
    if (hasBilibili) {
      try {
        const res2 = await getbiliUserinfo()
        setBiliUserinfo(res2.data)
      } catch (error) {
        console.warn('读取 Bilibili 登录状态失败:', error)
      }
    }
  }

  const loadResourceRepoConfig = async () => {
    try {
      const res = await getResourceRepo()
      setResourceRepoUrl(res.data?.repoUrl || '')

      // 同时加载版本信息和分支/标签列表
      await Promise.all([loadVersionInfo(), loadRepoRefs()])
    } catch (error) {
      console.error('加载资源仓库配置失败:', error)
    }
  }

  const loadRepoRefs = async () => {
    try {
      setRefsLoading(true)
      const res = await getRepoRefs()
      setRepoRefs({
        branches: res.data?.branches || [],
        tags: res.data?.tags || [],
        minServerVersion: res.data?.minServerVersion || null,
        appVersion: res.data?.appVersion || null,
      })
    } catch (error) {
      console.error('加载仓库分支/标签失败:', error)
    } finally {
      setRefsLoading(false)
    }
  }

  const loadVersionInfo = async () => {
    try {
      setLoadingVersions(true)
      const res = await getScraperVersions()
      setVersionInfo({
        localVersion: res.data?.localVersion || 'unknown',
        remoteVersion: res.data?.remoteVersion || null,
        officialVersion: res.data?.officialVersion || null,
        hasUpdate: res.data?.hasUpdate || false,
        localChangelog: res.data?.localChangelog || null,
        remoteChangelog: res.data?.remoteChangelog || null,
        officialChangelog: res.data?.officialChangelog || null,
        minFetchableVersion: res.data?.minFetchableVersion || null,
      })
      return res.data
    } catch (error) {
      console.error('加载版本信息失败:', error)
      return null
    } finally {
      setLoadingVersions(false)
    }
  }

  // 加载自动更新配置（后端轮询，前端只控制开关）
  const loadAutoUpdateConfig = async () => {
    try {
      const res = await getScraperAutoUpdate()
      const enabled = res.data?.enabled || false
      setAutoUpdateEnabled(enabled)
    } catch (error) {
      console.error('加载自动更新配置失败:', error)
    }
  }

  // 切换自动更新状态（后端轮询，前端只控制开关）
  const handleAutoUpdateToggle = async (checked) => {
    try {
      setAutoUpdateLoading(true)
      // 获取当前配置的间隔时间，默认30分钟
      const currentConfig = await getScraperAutoUpdate()
      const interval = currentConfig.data?.interval || 30
      await saveScraperAutoUpdate({ enabled: checked, interval })
      setAutoUpdateEnabled(checked)
      if (checked) {
        messageApi.success(t('scrapers.autoUpdateEnabled', { interval }))
      } else {
        messageApi.success(t('scrapers.autoUpdateDisabled'))
      }
    } catch (error) {
      messageApi.error(t('scrapers.saveAutoUpdateFailed'))
    } finally {
      setAutoUpdateLoading(false)
    }
  }

  // 加载全量替换配置
  const loadFullReplaceConfig = async () => {
    try {
      const res = await getScraperFullReplace()
      const enabled = res.data?.enabled || false
      setFullReplaceEnabled(enabled)
    } catch (error) {
      console.error('加载全量替换配置失败:', error)
    }
  }

  // 切换全量替换状态
  const handleFullReplaceToggle = async (checked) => {
    try {
      setFullReplaceLoading(true)
      await saveScraperFullReplace({ enabled: checked })
      setFullReplaceEnabled(checked)
      if (checked) {
        messageApi.success(t('scrapers.fullReplaceEnabled'))
      } else {
        messageApi.success(t('scrapers.fullReplaceDisabled'))
      }
    } catch (error) {
      messageApi.error(t('scrapers.saveFullReplaceFailed'))
    } finally {
      setFullReplaceLoading(false)
    }
  }

  // 通过 SSE 订阅下载任务进度
  const subscribeDownloadProgress = (taskId) => {
    const token = Cookies.get('danmu_token')
    if (!token) {
      messageApi.error(t('scrapers.noAuthToken'))
      setLoadingResources(false)
      return
    }

    // 标记任务是否已完成（用于忽略连接断开错误）
    let taskCompleted = false
    const showManualRestart = () => {
      messageApi.warning(t('scrapers.manualRestartRequired'), 10)
      setDownloadProgress(prev => ({ ...prev, visible: false, isRestarting: false }))
      setLoadingResources(false)
    }

    fetchEventSource(`/api/ui/scrapers/download/progress/${taskId}`, {
      method: 'GET',
      headers: {
        Authorization: `Bearer ${token}`,
      },
      onopen: async response => {
        if (!response.ok) {
          throw new Error(`连接失败: ${response.status}`)
        }
      },
      onmessage: event => {
        try {
          const data = JSON.parse(event.data)

          if (data.type === 'progress') {
            // 更新进度
            // 当 total = 0 时（无需下载），显示 100%；否则按实际进度计算
            // 当 current = total 且 total > 0 时，也显示 100%（下载完成，可能在热加载中）
            let progress = 0
            if (data.total === 0) {
              // 无需下载的情况，直接显示 100%
              progress = 100
            } else if (data.current >= data.total) {
              // 下载完成（可能在热加载或部署阶段）
              progress = 100
            } else {
              progress = Math.round((data.current / data.total) * 100)
            }

            setDownloadProgress(prev => ({
              ...prev,
              current: data.current,
              total: data.total,
              progress: progress,
              scraper: data.current_file,
              message: data.messages?.slice(-1)[0] || prev.message
            }))

            // 检查状态 - 只更新显示，不处理完成逻辑（统一在 done 消息中处理）
            if (data.status === 'completed') {
              const downloadedCount = data.downloaded_count || 0
              const skippedCount = data.skipped_count || 0
              const failedCount = data.failed_count || 0

              // 只更新进度显示，完成逻辑统一在 done 消息中处理
              if (data.manual_restart) {
                setDownloadProgress(prev => ({ ...prev, progress: 100, message: t('scrapers.manualRestartRequired') }))
              } else if (data.need_restart) {
                setDownloadProgress(prev => ({
                  ...prev,
                  progress: 100,
                  message: t('scrapers.downloadDoneRestart', { downloaded: downloadedCount, skipped: skippedCount })
                }))
              } else {
                setDownloadProgress(prev => ({
                  ...prev,
                  progress: 100,
                  message: t('scrapers.downloadDoneFailed', { downloaded: downloadedCount, skipped: skippedCount, failed: failedCount })
                }))
              }
              // 不在这里设置 taskCompleted 和刷新，等待 done 消息统一处理
            }

            if (data.status === 'failed') {
              taskCompleted = true
              const failMsg = data.error_message || t('scrapers.downloadFailed')
              // why：下载校验失败（如版本不满足）改为写入感叹号弹框，不单独弹 toast
              setCheckFailureMsg(failMsg)
              setCheckDismissed(false)
              setDownloadProgress({
                visible: false,
                current: 0,
                total: 0,
                progress: 0,
                message: '',
                scraper: '',
                isRestarting: false
              })
              setLoadingResources(false)
            }

            if (data.status === 'cancelled') {
              taskCompleted = true
              messageApi.info(t('scrapers.downloadCancelled'))
              setDownloadProgress({
                visible: false,
                current: 0,
                total: 0,
                progress: 0,
                message: '',
                scraper: '',
                isRestarting: false
              })
              setLoadingResources(false)
            }
          }

          // 处理重启通知
          if (data.type === 'restart') {
            taskCompleted = true
            messageApi.info(data.message || t('scrapers.scraperUpdateDoneRestartSoon'))
            setDownloadProgress(prev => ({
              ...prev,
              progress: 100,
              message: data.message || t('scrapers.scraperUpdateDoneRestartSoon')
            }))
            // 不立即关闭进度条，等待 done 消息
          }

          if (data.type === 'done') {
            taskCompleted = true

            // 失败/取消状态：关闭进度条，错误消息已由 error_message 字段或感叹号弹框处理
            if (data.status === 'failed' || data.status === 'cancelled') {
              if (data.status === 'failed') {
                const failMsg = data.error_message || t('scrapers.downloadFailed')
                setCheckFailureMsg(failMsg)
                setCheckDismissed(false)
              } else {
                messageApi.info(t('scrapers.downloadCancelled'))
              }
              setDownloadProgress({
                visible: false,
                current: 0,
                total: 0,
                progress: 0,
                message: '',
                scraper: '',
                isRestarting: false
              })
              setLoadingResources(false)
              throw new Error('任务完成，停止 SSE')
            }

            // 手动重启不会自动离线，不进入两分钟轮询。
            if (data.manual_restart) {
              showManualRestart()
              throw new Error('任务完成，停止 SSE')
            }
            // 检查是否需要重启
            if (data.need_restart) {
              messageApi.info(t('scrapers.scraperUpdateDoneRestart'))
              setDownloadProgress(prev => ({
                ...prev,
                progress: 0,  // 重置进度，用于显示重启等待进度
                message: t('scrapers.scraperUpdateDoneRestart'),
                isRestarting: true
              }))

              // 轮询检测服务是否恢复，最多等待 120 秒
              const checkServiceReady = async () => {
                const maxWaitSeconds = 120  // 最大等待时间
                const checkInterval = 2000   // 每 2 秒检测一次
                let waitSeconds = 0
                let serviceWentDown = false  // 标记服务是否已经停止过

                // 第一阶段：等待服务停止（最多等待 30 秒）
                setDownloadProgress(prev => ({
                  ...prev,
                  progress: 0,
                  message: t('scrapers.waitingContainerStop')
                }))

                for (let i = 0; i < 30; i++) {
                  waitSeconds++
                  const restartProgress = Math.round((waitSeconds / maxWaitSeconds) * 100)
                  setDownloadProgress(prev => ({
                    ...prev,
                    progress: Math.min(restartProgress, 25),  // 第一阶段最多 25%
                    message: t('scrapers.waitingContainerStopSec', { sec: waitSeconds })
                  }))

                  try {
                    const response = await fetch('/api/ui/version', {
                      method: 'GET',
                      signal: AbortSignal.timeout(2000)
                    })
                    if (!response.ok) {
                      // 服务返回错误，认为已停止
                      serviceWentDown = true
                      break
                    }
                  } catch (e) {
                    // 服务不可用，认为已停止
                    serviceWentDown = true
                    break
                  }

                  await new Promise(resolve => setTimeout(resolve, 1000))
                }

                // SSE 完成后 Docker 仍可能拒绝重启，不能把一直在线误判成恢复成功。
                if (!serviceWentDown) {
                  try {
                    const status = await fetch(`/api/ui/scrapers/download/cached-status/${taskId}`, {
                      headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(3000),
                    })
                    if (status.ok && (await status.json()).data?.manual_restart) {
                      showManualRestart()
                      return
                    }
                  } catch { /* 重启过程中查询失败，继续检测恢复。 */ }
                }

                // 第二阶段：等待服务恢复
                for (let i = 0; i < 60; i++) {  // 最多尝试 60 次
                  // 更新等待状态和进度
                  const restartProgress = Math.round((waitSeconds / maxWaitSeconds) * 100)
                  setDownloadProgress(prev => ({
                    ...prev,
                    progress: Math.min(restartProgress, 95),  // 最多显示 95%，留 5% 给完成
                    message: t('scrapers.waitingServiceRecover', { sec: waitSeconds })
                  }))

                  try {
                    // 使用 /api/ui/version 接口检测服务是否完全启动
                    const response = await fetch('/api/ui/version', {
                      method: 'GET',
                      signal: AbortSignal.timeout(3000)
                    })
                    if (response.ok) {
                      // 服务恢复，刷新界面
                      setDownloadProgress(prev => ({
                        ...prev,
                        progress: 100,
                        message: t('scrapers.serviceRecoveredRefreshing')
                      }))
                      await new Promise(resolve => setTimeout(resolve, 500))
                      setDownloadProgress({
                        visible: false,
                        current: 0,
                        total: 0,
                        progress: 0,
                        message: '',
                        scraper: '',
                        isRestarting: false
                      })
                      messageApi.success(t('scrapers.containerRestartDone'))
                      getInfo()
                      loadVersionInfo()
                      setLoadingResources(false)
                      return
                    }
                  } catch (e) {
                    // 服务还未恢复，继续等待
                  }

                  // 等待 checkInterval 毫秒，同时更新秒数
                  for (let j = 0; j < checkInterval / 1000; j++) {
                    await new Promise(resolve => setTimeout(resolve, 1000))
                    waitSeconds++
                    const restartProgress = Math.round((waitSeconds / maxWaitSeconds) * 100)
                    setDownloadProgress(prev => ({
                      ...prev,
                      progress: Math.min(restartProgress, 95),
                      message: t('scrapers.waitingServiceRecover', { sec: waitSeconds })
                    }))
                  }
                }

                // 超时，关闭进度条并提示用户手动刷新
                setDownloadProgress({
                  visible: false,
                  current: 0,
                  total: 0,
                  progress: 0,
                  message: '',
                  scraper: '',
                  isRestarting: false
                })
                messageApi.warning(t('scrapers.containerRestartTimeout'))
                setLoadingResources(false)
              }

              checkServiceReady()
            } else {
              // 不需要重启的情况（首次下载热加载完成 或 所有弹幕源都是最新的）
              // 优先使用后端返回的 success_message，否则使用默认消息
              const successMsg = data.success_message || t('scrapers.scraperLoadDone')
              messageApi.success(successMsg)

              // 显示刷新动画
              setDownloadProgress(prev => ({
                ...prev,
                progress: 100,
                message: t('scrapers.refreshingPageData'),
                isRestarting: true  // 复用重启动画
              }))

              // 延迟关闭进度条并刷新数据
              setTimeout(() => {
                setDownloadProgress({
                  visible: false,
                  current: 0,
                  total: 0,
                  progress: 0,
                  message: '',
                  scraper: '',
                  isRestarting: false
                })
                getInfo()
                loadVersionInfo()
                setLoadingResources(false)
              }, 1500)
            }

            // SSE 流正常结束
            throw new Error('任务完成，停止 SSE')
          }

          if (data.type === 'error') {
            taskCompleted = true
            const failMsg = data.message || t('scrapers.downloadFailed')
            setCheckFailureMsg(failMsg)
            setCheckDismissed(false)
            setDownloadProgress({
              visible: false,
              current: 0,
              total: 0,
              progress: 0,
              message: '',
              scraper: '',
              isRestarting: false
            })
            setLoadingResources(false)
            throw new Error('任务失败，停止 SSE')
          }
        } catch (e) {
          if (e.message.includes('停止 SSE')) {
            throw e
          }
          console.error('解析 SSE 消息失败:', e)
        }
      },
      onerror: error => {
        console.error('SSE 进度流错误:', error)
        // 如果任务已完成，忽略连接断开错误
        if (taskCompleted) {
          throw new Error('任务已完成，停止重试')
        }
        if (error.name !== 'AbortError') {
          // SSE 断开时，尝试查询缓存的任务状态（可能是容器重启导致的断开）

          // 使用 fetch 直接查询，避免 axios 拦截器的影响
          const token = Cookies.get('danmu_token')
          fetch(`/api/ui/scrapers/download/cached-status/${taskId}`, {
            headers: { Authorization: `Bearer ${token}` }
          })
            .then(res => res.json())
            .then(result => {
              if (result.found && result.data) {
                const data = result.data
                if (data.status === 'completed') {
                  // 任务已完成，可能是容器重启前完成的
                  taskCompleted = true
                  const downloadedCount = data.downloaded_count || 0
                  const skippedCount = data.skipped_count || 0


                  if (data.manual_restart) {
                    showManualRestart()
                    return
                  } else if (data.need_restart) {
                    // 容器正在重启，不在这里刷新，让 checkServiceReady() 处理
                    setDownloadProgress(prev => ({
                      ...prev,
                      progress: 100,
                      message: t('scrapers.downloadDoneContainerRestart', { downloaded: downloadedCount, skipped: skippedCount }),
                      isRestarting: true
                    }))
                    // 不刷新，直接返回
                    return
                  } else {
                    messageApi.success(t('scrapers.downloadDoneSimple', { downloaded: downloadedCount, skipped: skippedCount }))
                    setDownloadProgress(prev => ({
                      ...prev,
                      progress: 100,
                      message: t('scrapers.downloadDoneSimple', { downloaded: downloadedCount, skipped: skippedCount })
                    }))
                  }

                  // 只有不需要重启时才延迟刷新
                  setTimeout(() => {
                    setDownloadProgress({
                      visible: false,
                      current: 0,
                      total: 0,
                      progress: 0,
                      message: '',
                      scraper: '',
                      isRestarting: false
                    })
                    getInfo()
                    loadVersionInfo()
                    setLoadingResources(false)
                  }, 2000)
                } else if (data.status === 'failed') {
                  const failMsg = data.error_message || t('scrapers.downloadFailed')
                  setCheckFailureMsg(failMsg)
                  setCheckDismissed(false)
                  setDownloadProgress({
                    visible: false,
                    current: 0,
                    total: 0,
                    progress: 0,
                    message: '',
                    scraper: '',
                    isRestarting: false
                  })
                  setLoadingResources(false)
                } else {
                  // 任务状态未知，显示错误
                  messageApi.error(t('scrapers.progressConnError'))
                  setDownloadProgress({
                    visible: false,
                    current: 0,
                    total: 0,
                    progress: 0,
                    message: '',
                    scraper: '',
                    isRestarting: false
                  })
                  setLoadingResources(false)
                }
              } else {
                // 缓存中没有找到任务状态，显示错误
                messageApi.error(t('scrapers.progressConnError'))
                setDownloadProgress({
                  visible: false,
                  current: 0,
                  total: 0,
                  progress: 0,
                  message: '',
                  scraper: '',
                  isRestarting: false
                })
                setLoadingResources(false)
              }
            })
            .catch(fetchError => {
              console.error('查询缓存状态失败:', fetchError)
              // 查询失败，可能是容器正在重启，显示友好提示
              messageApi.warning(t('scrapers.connectionLostRefresh'))
              setDownloadProgress(prev => ({
                ...prev,
                message: t('scrapers.connectionLostRestart')
              }))
              // 不立即关闭进度条，让用户看到提示
              setTimeout(() => {
                setDownloadProgress({
                  visible: false,
                  current: 0,
                  total: 0,
                  progress: 0,
                  message: '',
                  scraper: '',
                  isRestarting: false
                })
                setLoadingResources(false)
              }, 3000)
            })
        }
        throw error
      },
    }).catch(error => {
      if (!error.message?.includes('停止')) {
        console.error('SSE 流错误:', error)
      }
    })
  }

  const handleLoadResources = async () => {
    if (!resourceRepoUrl.trim()) {
      messageApi.error(t('scrapers.inputRepoUrl'))
      return
    }

    try {
      setLoadingResources(true)

      // 保存配置
      await saveResourceRepo({ repoUrl: resourceRepoUrl })

      // 重置进度状态
      setDownloadProgress({
        visible: true,
        current: 0,
        total: 0,
        progress: 0,
        message: t('scrapers.startingDownloadTask'),
        scraper: '',
        isRestarting: false
      })

      // 启动后台下载任务
      const res = await startScraperDownload({
        repoUrl: resourceRepoUrl,
        fullReplace: fullReplaceEnabled,
        branch: selectedBranch  // 添加分支参数
      })

      const taskId = res.data.task_id
      if (!taskId) {
        throw new Error('启动下载任务失败')
      }

      // 保存任务 ID 以便取消
      currentDownloadTaskId.current = taskId

      setDownloadProgress(prev => ({
        ...prev,
        message: t('scrapers.downloadTaskStarted')
      }))

      // 通过 SSE 订阅任务进度
      subscribeDownloadProgress(taskId)

    } catch (error) {
      messageApi.error(error.response?.data?.detail || t('scrapers.startDownloadFailed'))
      setDownloadProgress({
        visible: false,
        current: 0,
        total: 0,
        progress: 0,
        message: '',
        scraper: '',
        isRestarting: false
      })
      setLoadingResources(false)
    }
  }

  const handleUploadPackage = async (file) => {
    // 验证文件对象
    if (!file || !(file instanceof File)) {
      messageApi.error(t('scrapers.invalidFile'))
      return false
    }

    const formData = new FormData()
    formData.append('file', file)

    setUploadingPackage(true)

    try {
      const res = await uploadScraperPackage(formData, {
        headers: {
          'Content-Type': 'multipart/form-data'
        }
      })

      const responseData = res.data || {}
      const needRestart = responseData.need_restart
      const autoRestart = responseData.auto_restart

      if (needRestart) {
        // 需要重启容器
        if (autoRestart) {
          // 自动重启：显示等待进度
          messageApi.info(responseData.message || t('scrapers.uploadSuccessRestart'))
          setDownloadProgress({
            visible: true,
            current: 0,
            total: 0,
            progress: 0,
            message: t('scrapers.containerRestarting'),
            scraper: '',
            isRestarting: true
          })

          // 轮询检测服务是否恢复
          const checkServiceReady = async () => {
            const maxWaitSeconds = 120
            let waitSeconds = 0

            // 第一阶段：等待服务停止
            setDownloadProgress(prev => ({
              ...prev,
              progress: 0,
              message: t('scrapers.waitingContainerStop')
            }))

            for (let i = 0; i < 30; i++) {
              waitSeconds++
              const restartProgress = Math.round((waitSeconds / maxWaitSeconds) * 100)
              setDownloadProgress(prev => ({
                ...prev,
                progress: Math.min(restartProgress, 25),
                message: t('scrapers.waitingContainerStopSec', { sec: waitSeconds })
              }))

              try {
                const response = await fetch('/api/ui/version', {
                  method: 'GET',
                  signal: AbortSignal.timeout(2000)
                })
                if (!response.ok) {
                  break
                }
              } catch {
                break
              }

              await new Promise(resolve => setTimeout(resolve, 1000))
            }

            // 第二阶段：等待服务恢复
            for (let i = 0; i < 60; i++) {
              const restartProgress = Math.round((waitSeconds / maxWaitSeconds) * 100)
              setDownloadProgress(prev => ({
                ...prev,
                progress: Math.min(restartProgress, 95),
                message: t('scrapers.waitingServiceRecover', { sec: waitSeconds })
              }))

              try {
                const response = await fetch('/api/ui/version', {
                  method: 'GET',
                  signal: AbortSignal.timeout(3000)
                })
                if (response.ok) {
                  setDownloadProgress(prev => ({
                    ...prev,
                    progress: 100,
                    message: t('scrapers.serviceRecoveredRefreshing')
                  }))
                  await new Promise(resolve => setTimeout(resolve, 500))
                  setDownloadProgress({
                    visible: false,
                    current: 0,
                    total: 0,
                    progress: 0,
                    message: '',
                    scraper: '',
                    isRestarting: false
                  })
                  messageApi.success(t('scrapers.containerRestartDone'))
                  await getInfo()
                  await loadVersionInfo()
                  return
                }
              } catch (e) {
                // 继续等待
              }

              for (let j = 0; j < 2; j++) {
                await new Promise(resolve => setTimeout(resolve, 1000))
                waitSeconds++
                const restartProgress = Math.round((waitSeconds / maxWaitSeconds) * 100)
                setDownloadProgress(prev => ({
                  ...prev,
                  progress: Math.min(restartProgress, 95),
                  message: t('scrapers.waitingServiceRecover', { sec: waitSeconds })
                }))
              }
            }

            // 超时
            setDownloadProgress({
              visible: false,
              current: 0,
              total: 0,
              progress: 0,
              message: '',
              scraper: '',
              isRestarting: false
            })
            messageApi.warning(t('scrapers.containerRestartTimeout'))
          }

          checkServiceReady()
        } else {
          // 手动重启：显示提示信息
          messageApi.warning(responseData.message || t('scrapers.uploadSuccessManualRestart'))
        }
      } else {
        // 不需要重启（首次上传热加载）
        messageApi.success(responseData.message || t('scrapers.uploadSuccess'))

        // 延迟刷新,等待后台热加载完成
        setTimeout(async () => {
          try {
            await getInfo()
            await loadVersionInfo()
          } catch (error) {
            console.error('刷新信息失败:', error)
          }
        }, 2500)
      }
    } catch (error) {
      // why：离线包版本校验失败（400）改为写入感叹号弹框，不单独弹 toast
      const failDetail = error.response?.data?.detail || t('scrapers.uploadFailed')
      setCheckFailureMsg(failDetail)
      setCheckDismissed(false)
    } finally {
      setUploadingPackage(false)
    }

    // 返回 false 阻止 Upload 组件的默认上传行为
    return false
  }

  const handleDragEnd = event => {
    const { active, over } = event

    // 拖拽无效或未改变位置
    if (!over || active.id === over.id) {
      setActiveItem(null)
      return
    }

    // 找到原位置和新位置
    const activeIndex = list.findIndex(item => item.providerName === active.id)
    const overIndex = list.findIndex(item => item.providerName === over.id)

    if (activeIndex !== -1 && overIndex !== -1) {
      // 1. 重新排列数组
      const newList = [...list]
      const [movedItem] = newList.splice(activeIndex, 1)
      newList.splice(overIndex, 0, movedItem)

      // 2. 重新计算所有项的display_order（从1开始连续编号）
      const updatedList = newList.map((item, index) => ({
        ...item,
        displayOrder: index + 1, // 排序值从1开始
      }))

      // 3. 更新状态
      setList(updatedList)
      setScrapers(updatedList)
      messageApi.success(
        t('scrapers.sortUpdated', { name: movedItem.providerName, position: overIndex + 1 })
      )
    }

    setActiveItem(null)
  }

  // 处理拖拽开始
  const handleDragStart = event => {
    const { active } = event
    // 找到当前拖拽的项
    const item = list.find(item => item.providerName === active.id)
    setActiveItem(item)
  }

  const handleChangeStatus = item => {
    const newList = list.map(it => {
      if (it.providerName === item.providerName) {
        return {
          ...it,
          isEnabled: !it.isEnabled,
        }
      } else {
        return it
      }
    })
    setList(newList)
    setScrapers(newList)
  }

  const handleConfig = async item => {
    const res = await getSingleScraper({
      name: item.providerName,
    })
    setOpen(true)
    setSetname(item.providerName)

    // 保存字段顺序和元数据（用于动态渲染）
    setCurrentFieldOrder(res.data?._uiFieldOrder || [
      "useProxy",
      "searchTimeout",
      "@custom",
      "enrichEnabled",
      "episodeBlacklist",
      "logRawResponses",
    ])
    setCurrentCustomFieldsMeta(res.data?._customFieldsMeta || {})
    setCurrentBaseFieldsConfig(res.data?._baseFieldsConfig || {})  // 读取基础字段配置

    const setNameCapitalize = `${item.providerName.charAt(0).toUpperCase()}${item.providerName.slice(1)}`

    // 动态地为所有可配置字段设置表单初始值
    const dynamicInitialValues = {}
    if (item.configurableFields) {
      for (const [key, fieldInfo] of Object.entries(item.configurableFields)) {
        const camelKey = key.replace(/_([a-z])/g, g => g[1].toUpperCase())
        const config = parseFieldConfig(fieldInfo)
        let value = res.data?.[camelKey]

        // 如果是 boolean 类型，需要将字符串转换为真正的 boolean
        if (config.type === 'boolean') {
          if (typeof value === 'string') {
            value = value === 'true' || value === '1'
          } else if (typeof value === 'number') {
            value = value !== 0
          } else {
            value = Boolean(value)
          }
        }

        dynamicInitialValues[camelKey] = value
      }
    }

    form.setFieldsValue({
      [`scraper${setNameCapitalize}LogResponses`]:
        res.data?.[`scraper${setNameCapitalize}LogResponses`] ?? false,
      [`${item.providerName}EpisodeBlacklistRegex`]:
        res.data?.[`${item.providerName}EpisodeBlacklistRegex`] || '',
      useProxy: res.data?.useProxy ?? false,
      [`scraper_${item.providerName}_search_timeout`]:
        parseInt(res.data?.[`scraper_${item.providerName}_search_timeout`]) || 30,
      // 信息增强：开关为布尔（后端存字符串 'true'/'false'），字段列表为字符串
      [`scraper_${item.providerName}_enrich_enabled`]:
        res.data?.[`scraper_${item.providerName}_enrich_enabled`] === true
        || res.data?.[`scraper_${item.providerName}_enrich_enabled`] === 'true',
      [`scraper_${item.providerName}_enrich_fields`]:
        res.data?.[`scraper_${item.providerName}_enrich_fields`] || '',
      ...dynamicInitialValues,
    })
  }

  const handleSaveSingleScraper = async () => {
    try {
      setConfirmLoading(true)
      const values = await form.validateFields()
      const setNameCapitalize = `${setname.charAt(0).toUpperCase()}${setname.slice(1)}`

      // 信息增强开关：后端 config 表存字符串，这里显式转为 'true'/'false'
      const enrichEnabledKey = `scraper_${setname}_enrich_enabled`
      if (values[enrichEnabledKey] !== undefined) {
        values[enrichEnabledKey] = values[enrichEnabledKey] ? 'true' : 'false'
      }

      await setSingleScraper({
        ...values,
        [`scraper${setNameCapitalize}LogResponses`]:
          values[`scraper${setNameCapitalize}LogResponses`],
        name: setname,
      })
      messageApi.success(t('scrapers.saveSuccess'))
    } catch (error) {
      console.error(error)
      messageApi.error(t('scrapers.saveFailed'))
    } finally {
      setConfirmLoading(false)
      setOpen(false)
      form.resetFields()
      getInfo() // 刷新列表以更新代理/日志图标状态
    }
  }

  // 动态渲染字段（根据后端 _uiFieldOrder 配置）
  const renderDynamicFields = (providerName) => {
    if (!providerName) return null

    // 使用 state 中的字段顺序和元数据
    const fieldOrder = currentFieldOrder
    const customFieldsMeta = currentCustomFieldsMeta
    const baseFieldsConfig = currentBaseFieldsConfig  // 基础字段配置（含 hidden）

    const renderedFields = []

    fieldOrder.forEach((fieldKey) => {
      // 检查基础字段是否被配置为隐藏
      // 基础字段列表：proxyLogRow, logOnlyRow, useProxy, searchTimeout, enrichEnabled, episodeBlacklist, logRawResponses
      const baseFieldKeys = ['proxyLogRow', 'logOnlyRow', 'useProxy', 'searchTimeout', 'enrichEnabled', 'episodeBlacklist', 'logRawResponses']
      if (baseFieldKeys.includes(fieldKey)) {
        const fieldConfig = baseFieldsConfig[fieldKey] || {}
        if (fieldConfig.hidden === true) {
          return  // 跳过隐藏的基础字段
        }
      }

      // 通用字段渲染
      if (fieldKey === "proxyLogRow") {
        // 第一行：代理开关 + 日志开关（同行显示）
        renderedFields.push(
          <Form.Item key="proxyLogRow" className="mb-4">
            <div className="flex items-center gap-6">
              <Form.Item name="useProxy" valuePropName="checked" noStyle>
                <Switch />
              </Form.Item>
              <span>{t('scrapers.useProxy')}</span>
              <Form.Item
                name={`scraper${providerName.charAt(0).toUpperCase()}${providerName.slice(1)}LogResponses`}
                valuePropName="checked"
                noStyle
              >
                <Switch />
              </Form.Item>
              <span>{t('scrapers.logRawResponses')}</span>
            </div>
          </Form.Item>
        )
      } else if (fieldKey === "logOnlyRow") {
        // 第一行：仅日志开关（无代理开关，用于 dandanplay）
        renderedFields.push(
          <Form.Item key="logOnlyRow" label={t('scrapers.logRawResponses')} className="mb-4">
            <Form.Item
              name={`scraper${providerName.charAt(0).toUpperCase()}${providerName.slice(1)}LogResponses`}
              valuePropName="checked"
              noStyle
            >
              <Switch />
            </Form.Item>
          </Form.Item>
        )
      } else if (fieldKey === "searchTimeout") {
        renderedFields.push(
          <Form.Item
            key="searchTimeout"
            label={t('scrapers.searchTimeout')}
            tooltip={t('scrapers.searchTimeoutTip')}
            className="mb-4"
          >
            <div className="flex items-start gap-3">
              <div className="flex-1">
                <Form.Item name={`scraper_${providerName}_search_timeout`} noStyle>
                  <Slider
                    min={5}
                    max={100}
                    marks={{ 5: '5s', 15: '15s', 30: '30s', 60: '60s', 100: '100s' }}
                  />
                </Form.Item>
              </div>
              <div style={{ marginTop: 4 }}>
                <Form.Item name={`scraper_${providerName}_search_timeout`} noStyle>
                  <InputNumber min={5} max={100} controls={false} style={{ width: 80 }} addonAfter={t('scrapers.secondUnit')} />
                </Form.Item>
              </div>
            </div>
          </Form.Item>
        )
      } else if (fieldKey === "enrichEnabled") {
        // 信息增强：只显示开关，补全字段由各源在代码里硬编码
        renderedFields.push(
          <Form.Item
            key="enrichEnabled"
            name={`scraper_${providerName}_enrich_enabled`}
            label={t('scrapers.enrichEnabled')}
            tooltip={t('scrapers.enrichEnabledTip')}
            valuePropName="checked"
            className="mb-4"
          >
            <Switch />
          </Form.Item>
        )
      } else if (fieldKey === "episodeBlacklist") {
        renderedFields.push(
          <Form.Item
            key="episodeBlacklist"
            name={`${providerName}EpisodeBlacklistRegex`}
            label={
              <div
                className={
                  isMobile
                    ? 'flex flex-col items-start gap-1 w-full'
                    : 'flex items-center justify-between w-full'
                }
              >
                <span className="whitespace-nowrap">{t('scrapers.episodeBlacklist')}</span>
                <Space size="small" wrap>
                  <Button
                    size="small"
                    type="link"
                    onClick={handleFillDefaultBlacklist}
                    loading={loadingDefaultBlacklist}
                  >
                    {t('scrapers.fillSourceDefault')}
                  </Button>
                  <Button
                    size="small"
                    type="link"
                    onClick={handleFillCommonBlacklist}
                    loading={loadingCommonBlacklist}
                  >
                    {t('scrapers.fillCommonRules')}
                  </Button>
                  <Button
                    size="small"
                    type="link"
                    icon={<RobotOutlined />}
                    onClick={() => setAiRegexModalOpen(true)}
                  >
                    {t('scrapers.aiGenerate')}
                  </Button>
                </Space>
              </div>
            }
            className="mb-4"
          >
            <Input.TextArea rows={isMobile ? 4 : 6} placeholder={t('scrapers.episodeBlacklistPlaceholder')} />
          </Form.Item>
        )
      } else if (fieldKey === "@custom") {
        // 渲染源特有字段
        Object.entries(customFieldsMeta).forEach(([key, meta]) => {
          renderedFields.push(renderCustomField(key, meta, providerName))
        })
      }
    })

    return renderedFields
  }

  // 渲染单个源特有字段（支持多种类型）
  // why: 后端配置 key 可能是下划线（如 dandanplay_auth_mode），但前端表单统一用驼峰
  //      （后端 GET/PUT 已对 dandanplay 做驼峰转换），故此处统一转换 name 与 conditional 引用
  const toCamelKey = (s) => s.replace(/_([a-z])/g, g => g[1].toUpperCase())

  const renderCustomField = (fieldKey, meta, providerName) => {
    const { conditional } = meta
    const formName = toCamelKey(fieldKey)

    // 条件显示逻辑：如果配置了 conditional，根据关联字段的值决定是否显示
    if (conditional) {
      const condField = toCamelKey(conditional.field)
      return (
        <Form.Item
          key={formName}
          noStyle
          shouldUpdate={(prev, cur) => prev[condField] !== cur[condField]}
        >
          {({ getFieldValue }) => {
            const shouldShow = getFieldValue(condField) === conditional.value
            if (!shouldShow) return null

            return renderFieldByType(formName, meta, providerName)
          }}
        </Form.Item>
      )
    }

    return renderFieldByType(formName, meta, providerName)
  }

  // 根据类型渲染字段
  const renderFieldByType = (fieldKey, meta, providerName) => {
    const { label, type, tooltip, placeholder, required, options, rows, prefix_icon, link } = meta

    // 标签处理：如果有链接，添加帮助图标
    const labelNode = link ? (
      <span>
        {label}{' '}
        <a href={link} target="_blank" rel="noopener noreferrer">
          <QuestionCircleOutlined className="cursor-pointer text-gray-400" />
        </a>
      </span>
    ) : label

    // 前缀图标映射
    const iconMap = {
      'KeyOutlined': <KeyOutlined className="text-gray-400" />,
      'LockOutlined': <LockOutlined className="text-gray-400" />,
    }
    const prefixIcon = prefix_icon ? iconMap[prefix_icon] : null

    const rules = required ? [{ required: true, message: `${t('common.pleaseInput')}${label}` }] : []

    switch (type) {
      case 'boolean':
        return (
          <Form.Item
            key={fieldKey}
            name={fieldKey}
            label={labelNode}
            valuePropName="checked"
            tooltip={tooltip}
            className="mb-4"
          >
            <Switch />
          </Form.Item>
        )

      case 'password':
        return (
          <Form.Item
            key={fieldKey}
            name={fieldKey}
            label={labelNode}
            tooltip={tooltip}
            rules={rules}
            className="mb-4"
          >
            <Input.Password
              prefix={prefixIcon}
              placeholder={placeholder || label}
            />
          </Form.Item>
        )

      case 'textarea':
        return (
          <Form.Item
            key={fieldKey}
            name={fieldKey}
            label={labelNode}
            tooltip={tooltip}
            rules={rules}
            className="mb-4"
          >
            <Input.TextArea
              rows={rows || 6}
              placeholder={placeholder}
            />
          </Form.Item>
        )

      case 'radio_group':
        return (
          <Form.Item
            key={fieldKey}
            label={labelNode}
            tooltip={tooltip}
            className="mb-4"
          >
            <Form.Item
              noStyle
              shouldUpdate={(prev, cur) => prev[fieldKey] !== cur[fieldKey]}
            >
              {({ getFieldValue, setFieldsValue }) => {
                const curVal = getFieldValue(fieldKey)
                const activeOpt = options?.find(o => o.value === curVal) || options?.[0]
                return (
                  <div className={`flex ${isMobile ? 'flex-col gap-2' : 'items-center gap-4'}`}>
                    <Switch
                      checkedChildren={options?.[1]?.label || ''}
                      unCheckedChildren={options?.[0]?.label || ''}
                      checked={curVal === options?.[1]?.value}
                      onChange={checked =>
                        setFieldsValue({ [fieldKey]: checked ? options[1].value : options[0].value })
                      }
                    />
                    <div className="text-sm text-gray-600">
                      {activeOpt?.description || ''}
                    </div>
                  </div>
                )
              }}
            </Form.Item>
          </Form.Item>
        )

      case 'number':
        return (
          <Form.Item
            key={fieldKey}
            name={fieldKey}
            label={labelNode}
            tooltip={tooltip}
            rules={rules}
            className="mb-4"
          >
            <InputNumber
              min={meta.min}
              max={meta.max}
              step={meta.step}
              placeholder={placeholder}
              style={{ width: '100%' }}
            />
          </Form.Item>
        )

      case 'select':
        return (
          <Form.Item
            key={fieldKey}
            name={fieldKey}
            label={labelNode}
            tooltip={tooltip}
            rules={rules}
            className="mb-4"
          >
            <Select placeholder={placeholder || t('scrapers.pleaseSelect')}>
              {(options || []).map(opt => (
                <Select.Option key={opt.value} value={opt.value}>
                  {opt.label}
                </Select.Option>
              ))}
            </Select>
          </Form.Item>
        )

      case 'url':
        return (
          <Form.Item
            key={fieldKey}
            name={fieldKey}
            label={labelNode}
            tooltip={tooltip}
            rules={rules}
            className="mb-4"
          >
            <Input prefix={prefixIcon} placeholder={placeholder || 'https://example.com'} />
          </Form.Item>
        )

      case 'action': {
        // action 类型：渲染一个按钮，点击时调用后端 action
        const { actionName, buttonText, buttonType, confirmText, successMessage, errorMessage } = meta
        return (
          <Form.Item key={fieldKey} label={labelNode} tooltip={tooltip} className="mb-4">
            <Button
              type={buttonType || 'default'}
              onClick={async () => {
                if (confirmText) {
                  modalApi.confirm({
                    title: t('scrapers.confirmAction'),
                    content: confirmText,
                    okText: t('common.confirm'),
                    cancelText: t('common.cancel'),
                    onOk: async () => {
                      await handleActionClick(providerName, actionName, successMessage, errorMessage)
                    },
                  })
                } else {
                  await handleActionClick(providerName, actionName, successMessage, errorMessage)
                }
              }}
            >
              {buttonText || meta.label}
            </Button>
          </Form.Item>
        )
      }

      case 'qrcode_login':
        // 二维码登录组件（bilibili 专用），渲染登录态/扫码入口
        return (
          <div key={fieldKey}>
            {renderBiliLoginSection()}
          </div>
        )

      case 'string':
      default:
        return (
          <Form.Item
            key={fieldKey}
            name={fieldKey}
            label={labelNode}
            tooltip={tooltip}
            rules={rules}
            className="mb-4"
          >
            <Input
              prefix={prefixIcon}
              placeholder={placeholder || label}
            />
          </Form.Item>
        )
    }
  }

  // bilibili 登录信息渲染（可被 qrcode_login 类型字段调用）
  const renderBiliLoginSection = () => {
    return (
      <div className="text-center">
        {biliUserinfo.isLogin ? (
          <div className="text-center">
            <div className={`flex ${isMobile ? 'flex-col items-center gap-2' : 'items-center justify-center gap-2'} mb-4`}>
              <img
                className={`${isMobile ? 'w-8 h-8' : 'w-10 h-10'} rounded-full`}
                src={biliUserinfo.face}
                alt="avatar"
              />
              <span>{biliUserinfo.uname}</span>
              {biliUserinfo.vipStatus === 1 && (
                <Tag color={biliUserinfo.vipType === 2 ? '#f50' : '#2db7f5'}>
                  {biliUserinfo.vipType === 2 ? t('scrapers.annualVip') : t('scrapers.vip')}
                </Tag>
              )}
            </div>
            <Button type="primary" danger onClick={handleBiliLogout}>
              {t('scrapers.logout')}
            </Button>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-4 w-full max-w-md mx-auto p-4">
            <div className="flex flex-col items-center gap-4">
              <Button
                disabled={!biliQrcodeChecked}
                type="primary"
                loading={biliQrcodeLoading}
                onClick={handleBiliQrcode}
              >
                {t('scrapers.scanLogin')}
              </Button>
              <div className="flex items-center gap-2">
                <Checkbox
                  checked={biliQrcodeChecked}
                  onChange={(e) => {
                    if (e.target.checked) {
                      setShowDisclaimerModal(true)
                    } else {
                      setBiliQrcodeChecked(false)
                    }
                  }}
                />
                <span
                  className="cursor-pointer text-sm"
                  onClick={() => setShowDisclaimerModal(true)}
                >
                  {t('scrapers.agreeDisclaimer')}
                </span>
              </div>
            </div>
          </div>
        )}
      </div>
    )
  }

  const startBiliLoginPoll = data => {
    timer.current = window.setInterval(() => {
      pollBiliLogin({
        qrcodeKey: data.qrcodeKey,
      })
        .then(res => {
          if (res.data.code === 86038) {
            clearInterval(timer.current)
            setBiliQrcodeStatus('expire')
          } else if (res.data.code === 86090) {
            setBiliQrcodeStatus('mobileConfirm')
          } else if (res.data.code === 0) {
            // 登录成功
            clearInterval(timer.current)
            setBiliLoginOpen(false)
            setOpen(false)
            getInfo()
          }
        })
        .catch(() => {
          setBiliQrcodeStatus('error')
          clearInterval(timer.current)
        })
    }, 1000)
  }

  useEffect(() => {
    return () => {
      clearInterval(timer.current)
    }
  }, [])

  const handleBiliQrcode = async () => {
    try {
      const res = await getbiliLoginQrcode()
      setBiliQrcode(res.data)
      setBiliQrcodeLoading(true)
      setBiliLoginOpen(true)
      startBiliLoginPoll(res.data)
      setBiliQrcodeStatus('')
    } catch (error) {
      messageApi.error(t('scrapers.getQrcodeFailed'))
    } finally {
      setBiliQrcodeLoading(false)
    }
  }

  const cancelBiliLogin = () => {
    setBiliLoginOpen(false)
    clearInterval(timer.current)
    setBiliQrcodeStatus('')
  }

  // 填充源默认分集黑名单
  const handleFillDefaultBlacklist = async () => {
    if (!setname) return
    try {
      setLoadingDefaultBlacklist(true)
      const res = await getScraperDefaultBlacklist(setname)
      if (res.data && res.data.defaultBlacklist) {
        form.setFieldValue(`${setname}EpisodeBlacklistRegex`, res.data.defaultBlacklist)
        messageApi.success(t('scrapers.filledSourceDefaultRules'))
      } else {
        messageApi.warning(t('scrapers.noSourceDefaultRules'))
      }
    } catch (error) {
      messageApi.error(t('scrapers.getSourceDefaultRulesFailed'))
    } finally {
      setLoadingDefaultBlacklist(false)
    }
  }

  // 填充通用分集黑名单
  const handleFillCommonBlacklist = async () => {
    if (!setname) return
    try {
      setLoadingCommonBlacklist(true)
      const res = await getCommonBlacklist()
      if (res.data && res.data.commonBlacklist) {
        form.setFieldValue(`${setname}EpisodeBlacklistRegex`, res.data.commonBlacklist)
        messageApi.success(t('scrapers.filledCommonRules'))
      } else {
        messageApi.warning(t('scrapers.noCommonRules'))
      }
    } catch (error) {
      messageApi.error(t('scrapers.getCommonRulesFailed'))
    } finally {
      setLoadingCommonBlacklist(false)
    }
  }

  const handleAiGenerate = async () => {
    if (!aiRegexDesc.trim()) {
      messageApi.warning(t('scrapers.inputDescription'))
      return
    }
    setAiRegexLoading(true)
    setAiRegexResult('')
    try {
      const existing = form.getFieldValue(`${setname}EpisodeBlacklistRegex`) || ''
      const res = await generateRegex(aiRegexDesc.trim(), existing, 'episode_blacklist')
      if (res.data?.regex) {
        setAiRegexResult(res.data.regex)
      } else {
        messageApi.error(t('scrapers.aiNoValidRegex'))
      }
    } catch (e) {
      messageApi.error(e?.response?.data?.detail || t('scrapers.aiRegexGenFailed'))
    } finally {
      setAiRegexLoading(false)
    }
  }

  const handleApplyAiRegex = () => {
    if (!aiRegexResult) return
    const fieldKey = `${setname}EpisodeBlacklistRegex`
    form.setFieldValue(fieldKey, aiRegexResult)
    setAiRegexModalOpen(false)
    setAiRegexDesc('')
    setAiRegexResult('')
    messageApi.success(t('scrapers.aiRuleApplied'))
  }

  const handleBiliLogout = () => {
    modalApi.confirm({
      title: t('scrapers.clearCache'),
      zIndex: 1002,
      content: <div>{t('scrapers.confirmBiliLogout')}</div>,
      okText: t('common.confirm'),
      cancelText: t('common.cancel'),
      onOk: async () => {
        try {
          await biliLogout()
          getInfo()
          setBiliQrcodeStatus('')
        } catch (error) {
          console.error('退出 Bilibili 登录失败:', error)
          messageApi.error(t('scrapers.logoutFailed', '退出登录失败'))
        }
      },
    })
  }

  // 解析字段配置（兼容多种格式）
  const parseFieldConfig = (fieldInfo) => {
    if (typeof fieldInfo === 'string') {
      // 旧格式：仅label
      return { label: fieldInfo, type: 'string', tooltip: '' }
    } else if (Array.isArray(fieldInfo)) {
      // 元组格式：[label, type, tooltip]
      return {
        label: fieldInfo[0],
        type: fieldInfo[1] || 'string',
        tooltip: fieldInfo[2] || '',
        placeholder: '',
        options: [],
        min: undefined,
        max: undefined,
        step: undefined,
        rows: 4,
      }
    } else {
      // 新格式：完整对象
      return {
        type: 'string',
        tooltip: '',
        placeholder: '',
        options: [],
        rows: 4,
        ...fieldInfo,
      }
    }
  }

  // 处理 action 类型按钮点击
  const handleActionClick = async (providerName, actionName, successMessage, errorMessage) => {
    try {
      const res = await executeScraperAction(providerName, actionName)
      if (res.data?.success === false) {
        messageApi.error(res.data?.message || errorMessage || t('scrapers.operationFailed'))
      } else {
        messageApi.success(res.data?.message || successMessage || t('scrapers.operationSuccess'))
      }
    } catch (error) {
      console.error('Action error:', error)
      messageApi.error(error?.response?.data?.detail || errorMessage || t('scrapers.operationFailed'))
    }
  }

  return (
    <div className="my-6">
      {/* 资源仓库配置卡片。
          why：加 scraper-panel-card 类名，壁纸/玻璃主题下套用与批量管理面板一致的强磨砂透明效果，
          避免默认 .ant-card 0.75 白底在壁纸上盖成实白块（规则在 index.css 末尾） */}
      <Card title={t('scrapers.resourceRepo')} className="scraper-panel-card mb-6">
        <div className="space-y-4">
          <div>
            <div className="mb-2 text-sm text-gray-600">
              {t('scrapers.resourceRepoDesc')}
            </div>
            <div data-setup="sources" className={`flex gap-2 ${isMobile ? 'flex-col' : 'flex-row'}`}>
              <Input
                placeholder={t('scrapers.repoUrlPlaceholder')}
                value={resourceRepoUrl}
                onChange={(e) => setResourceRepoUrl(e.target.value)}
              />
              {/* 分支/版本选择器 */}
              <Select
                value={selectedBranch}
                onChange={setSelectedBranch}
                loading={refsLoading}
                style={{ width: isMobile ? '100%' : 180 }}
                placeholder={t('scrapers.selectBranchOrVersion')}
                onDropdownVisibleChange={(open) => {
                  if (open && repoRefs.branches.length === 0 && repoRefs.tags.length === 0) {
                    loadRepoRefs()
                  }
                }}
              >
                {repoRefs.branches.length > 0 || repoRefs.tags.length > 0 ? (
                  <>
                    {repoRefs.branches.length > 0 && (
                      <Select.OptGroup label={t('scrapers.branch')}>
                        {repoRefs.branches.map(b => (
                          <Select.Option key={`branch-${b}`} value={b}>{b}</Select.Option>
                        ))}
                      </Select.OptGroup>
                    )}
                    {repoRefs.tags.length > 0 && (
                      <Select.OptGroup label={t('scrapers.versionTag')}>
                        {repoRefs.tags.map(t => {
                          // 每个 tag 现在是 {name, minServerVersion} 对象
                          const tagName = typeof t === 'string' ? t : t.name
                          const tagMinVer = typeof t === 'string' ? null : t.minServerVersion
                          // 用当前服务器版本和该 tag 要求的最低服务器版本比较
                          const parseVer = (v) => (v || '').replace(/^v/i, '').split('.').map(Number)
                          const appVer = parseVer(repoRefs.appVersion)
                          const minVer = parseVer(tagMinVer)
                          const isDisabled = tagMinVer && appVer.length >= 3 && minVer.length >= 3 &&
                            (appVer[0] < minVer[0] ||
                              (appVer[0] === minVer[0] && appVer[1] < minVer[1]) ||
                              (appVer[0] === minVer[0] && appVer[1] === minVer[1] && appVer[2] < minVer[2]))
                          return (
                            <Select.Option key={`tag-${tagName}`} value={tagName} disabled={isDisabled}>
                              {tagName}{isDisabled ? ` (${t('scrapers.serverVersionRequired', { version: tagMinVer })})` : ''}
                            </Select.Option>
                          )
                        })}
                      </Select.OptGroup>
                    )}
                  </>
                ) : (
                  <>
                    <Select.Option value="main">main</Select.Option>
                    <Select.Option value="test">test</Select.Option>
                  </>
                )}
              </Select>
              {isMobile ? (
                <>
                  <Button
                    type="primary"
                    loading={loadingResources}
                    onClick={handleLoadResources}
                    className="w-full"
                  >
                    {t('scrapers.loadResources')}
                  </Button>
                  <div className="flex gap-2 w-full">
                    <Button
                      onClick={async () => {
                        if (!resourceRepoUrl.trim()) {
                          messageApi.error(t('scrapers.inputRepoUrl'))
                          return
                        }
                        try {
                          await saveResourceRepo({ repoUrl: resourceRepoUrl })
                          messageApi.success(t('scrapers.saveSuccess'))
                          await loadVersionInfo()
                        } catch (error) {
                          messageApi.error(error.response?.data?.detail || t('scrapers.saveFailed'))
                        }
                      }}
                      className="flex-1"
                      style={{ flex: 1, height: '30px' }}
                    >
                      {t('scrapers.save')}
                    </Button>
                    <Upload
                      beforeUpload={handleUploadPackage}
                      accept=".zip,.tar.gz,.tgz"
                      showUploadList={false}
                      disabled={uploadingPackage}
                      className="flex-1"
                      style={{ flex: 1, width: '100%' }}
                    >
                      <Button loading={uploadingPackage} disabled={uploadingPackage} className="w-full" style={{ width: '100%', minHeight: '10px', height: '30px' }}>
                        {t('scrapers.offlineUpload')}
                      </Button>
                    </Upload>
                  </div>
                </>
              ) : (
                <>
                  <Button
                    onClick={async () => {
                      if (!resourceRepoUrl.trim()) {
                        messageApi.error(t('scrapers.inputRepoUrl'))
                        return
                      }
                      try {
                        await saveResourceRepo({ repoUrl: resourceRepoUrl })
                        messageApi.success(t('scrapers.saveSuccess'))
                        await loadVersionInfo()
                      } catch (error) {
                        messageApi.error(error.response?.data?.detail || t('scrapers.saveFailed'))
                      }
                    }}
                  >
                    {t('scrapers.save')}
                  </Button>
                  <Button
                    type="primary"
                    loading={loadingResources}
                    onClick={handleLoadResources}
                  >
                    {t('scrapers.loadResources')}
                  </Button>
                  <Upload
                    beforeUpload={handleUploadPackage}
                    accept=".zip,.tar.gz,.tgz"
                    showUploadList={false}
                    disabled={uploadingPackage}
                  >
                    <Button loading={uploadingPackage} disabled={uploadingPackage}>
                      {t('scrapers.offlineUpload')}
                    </Button>
                  </Upload>
                </>
              )}
            </div>
          </div>

          {/* 下载进度条 */}
          {downloadProgress.visible && (
            <div className="mt-4">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-sm text-gray-600">
                  {downloadProgress.isRestarting && (
                    <span className="inline-block mr-2 animate-spin">⏳</span>
                  )}
                  {downloadProgress.message}
                </span>
                {!downloadProgress.isRestarting && (
                  <Button
                    size="small"
                    danger
                    onClick={async () => {
                      if (currentDownloadTaskId.current) {
                        try {
                          await cancelScraperDownload(currentDownloadTaskId.current)
                          messageApi.warning(t('scrapers.cancelledDownload'))
                        } catch (e) {
                          console.error('取消下载失败:', e)
                        }
                        currentDownloadTaskId.current = null
                      }
                      setDownloadProgress({
                        visible: false,
                        current: 0,
                        total: 0,
                        progress: 0,
                        message: '',
                        scraper: '',
                        isRestarting: false
                      })
                      setLoadingResources(false)
                    }}
                  >
                    {t('common.cancel')}
                  </Button>
                )}
              </div>
              <Progress
                percent={downloadProgress.progress}
                status={downloadProgress.isRestarting ? 'active' : (downloadProgress.progress === 100 ? 'success' : 'active')}
                strokeColor={downloadProgress.isRestarting ? {
                  '0%': '#faad14',
                  '100%': '#52c41a',
                } : {
                  '0%': '#108ee9',
                  '100%': '#87d068',
                }}
              />
            </div>
          )}

          {/* 版本信息 + 操作按钮（合并为一行，始终展示） */}
          <div className={`flex ${isMobile ? 'flex-col gap-4' : 'items-center justify-between'} mb-4`}>
              {/* why：内层嵌套 Card 在壁纸/玻璃主题下与外层 Card 的 0.75 白底叠加后接近实白，
                  加 scraper-version-card 类名让各主题单独透明化（规则在 index.css 末尾） */}
              <Card size="small" className={`scraper-version-card ${isMobile ? 'w-full' : ''}`}>
                <div className="flex flex-col gap-2">
                  {isMobile ? (
                    <div className="flex flex-col gap-2">
                      <div className="flex items-center justify-between">
                        {versionInfo.officialVersion && (
                          <>
                            <Typography.Text className="text-sm text-gray-600">{t('scrapers.mainRepo')}</Typography.Text>
                            <Typography.Text
                              code
                              style={{ color: '#ce1ea2ff', cursor: versionInfo.officialChangelog ? 'pointer' : 'default' }}
                              onClick={() => versionInfo.officialChangelog && setChangelogModal({ open: true, title: t('scrapers.mainRepoChangelog'), content: versionInfo.officialChangelog })}
                            >
                              {versionInfo.officialVersion}
                            </Typography.Text>
                          </>
                        )}
                        {versionInfo.remoteVersion && (
                          <>
                            <Typography.Text className="text-sm text-gray-600">{t('scrapers.remote')}</Typography.Text>
                            <Typography.Text
                              code
                              style={{ color: '#52c41a', cursor: versionInfo.remoteChangelog ? 'pointer' : 'default' }}
                              onClick={() => versionInfo.remoteChangelog && setChangelogModal({ open: true, title: t('scrapers.remoteChangelog'), content: versionInfo.remoteChangelog })}
                            >
                              {versionInfo.remoteVersion}
                            </Typography.Text>
                          </>
                        )}
                      </div>
                      <div className="flex gap-3">
                        <div className="flex items-center gap-8">
                          <Typography.Text className="text-sm text-gray-600">{t('scrapers.local')}</Typography.Text>
                          <Typography.Text
                            code
                            style={{ color: '#1890ff', cursor: versionInfo.localChangelog ? 'pointer' : 'default' }}
                            onClick={() => versionInfo.localChangelog && setChangelogModal({ open: true, title: t('scrapers.localChangelog'), content: versionInfo.localChangelog })}
                          >
                            {versionInfo.localVersion}
                          </Typography.Text>
                        </div>
                        <div className="ml-auto">
                          <Button
                            type="text"
                            onClick={loadVersionInfo}
                            style={{
                              color: '#ff69b4',
                              width: 60,
                              position: 'relative',
                              padding: 0,
                            }}
                          >
                            {loadingVersions ? (
                              <>
                                <Spin
                                  size="small"
                                  style={{
                                    position: 'absolute',
                                    left: '50%',
                                    top: '50%',
                                    transform: 'translate(-50%, -50%)',
                                  }}
                                />
                                <span style={{ opacity: 0 }}>{t('scrapers.refresh')}</span>
                              </>
                            ) : t('scrapers.refresh')}
                          </Button>
                        </div>
                      </div>
                      {/* 移动端：自动更新和全量替换开关 */}
                      <div className="flex items-center justify-between mt-2">
                        <div className="flex items-center gap-2">
                          <Typography.Text className="text-sm text-gray-600">{t('scrapers.autoUpdate')}</Typography.Text>
                          <Switch
                            size="small"
                            checked={autoUpdateEnabled}
                            loading={autoUpdateLoading}
                            checkedChildren={t('scrapers.switchOn')}
                            unCheckedChildren={t('scrapers.switchOff')}
                            onChange={handleAutoUpdateToggle}
                          />
                        </div>
                        <div className="flex items-center gap-2">
                          <Tooltip title={t('scrapers.fullReplaceTip')}>
                            <Typography.Text className="text-sm text-gray-600" style={{ cursor: 'help' }}>{t('scrapers.fullReplace')}</Typography.Text>
                          </Tooltip>
                          <Switch
                            size="small"
                            checked={fullReplaceEnabled}
                            loading={fullReplaceLoading}
                            checkedChildren={t('scrapers.switchOn')}
                            unCheckedChildren={t('scrapers.switchOff')}
                            onChange={handleFullReplaceToggle}
                          />
                        </div>
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center gap-4">
                      {versionInfo.officialVersion && (
                        <div className="flex items-center gap-2">
                          <Typography.Text className="text-sm text-gray-600">{t('scrapers.mainRepoVersion')}</Typography.Text>
                          <Typography.Text
                            code
                            style={{ color: '#ce1ea2ff', cursor: versionInfo.officialChangelog ? 'pointer' : 'default' }}
                            onClick={() => versionInfo.officialChangelog && setChangelogModal({ open: true, title: t('scrapers.mainRepoChangelog'), content: versionInfo.officialChangelog })}
                          >
                            {versionInfo.officialVersion}
                          </Typography.Text>
                        </div>
                      )}
                      {versionInfo.remoteVersion && (
                        <div className="flex items-center gap-2">
                          <Typography.Text className="text-sm text-gray-600">{t('scrapers.remoteVersion')}</Typography.Text>
                          <Typography.Text
                            code
                            style={{ color: '#52c41a', cursor: versionInfo.remoteChangelog ? 'pointer' : 'default' }}
                            onClick={() => versionInfo.remoteChangelog && setChangelogModal({ open: true, title: t('scrapers.remoteChangelog'), content: versionInfo.remoteChangelog })}
                          >
                            {versionInfo.remoteVersion}
                          </Typography.Text>
                        </div>
                      )}
                      <div className="flex items-center gap-2">
                        <Typography.Text className="text-sm text-gray-600">{t('scrapers.localVersion')}</Typography.Text>
                        <Typography.Text
                          code
                          style={{ color: '#1890ff', cursor: versionInfo.localChangelog ? 'pointer' : 'default' }}
                          onClick={() => versionInfo.localChangelog && setChangelogModal({ open: true, title: t('scrapers.localChangelog'), content: versionInfo.localChangelog })}
                        >
                          {versionInfo.localVersion}
                        </Typography.Text>
                      </div>
                      <div className="flex items-center gap-2">
                        <Typography.Text className="text-sm text-gray-600">{t('scrapers.autoUpdate')}</Typography.Text>
                        <Switch
                          size="small"
                          checked={autoUpdateEnabled}
                          loading={autoUpdateLoading}
                          checkedChildren={t('scrapers.switchOn')}
                          unCheckedChildren={t('scrapers.switchOff')}
                          onChange={handleAutoUpdateToggle}
                        />
                      </div>
                      <div className="flex items-center gap-2">
                        <Tooltip title={t('scrapers.fullReplaceTip')}>
                          <Typography.Text className="text-sm text-gray-600" style={{ cursor: 'help' }}>{t('scrapers.fullReplace')}</Typography.Text>
                        </Tooltip>
                        <Switch
                          size="small"
                          checked={fullReplaceEnabled}
                          loading={fullReplaceLoading}
                          checkedChildren={t('scrapers.switchOn')}
                          unCheckedChildren={t('scrapers.switchOff')}
                          onChange={handleFullReplaceToggle}
                        />
                      </div>
                      <Button
                        type="text"
                        onClick={loadVersionInfo}
                        style={{
                          color: '#ff69b4',
                          width: 60,
                          position: 'relative',
                          padding: 0,
                        }}
                      >
                        {loadingVersions ? (
                          <>
                            <Spin
                              size="small"
                              style={{
                                position: 'absolute',
                                left: '50%',
                                top: '50%',
                                transform: 'translate(-50%, -50%)',
                              }}
                            />
                            <span style={{ opacity: 0 }}>{t('scrapers.refresh')}</span>
                          </>
                        ) : t('scrapers.refresh')}
                      </Button>
                      {/* PC端：更新提示 + 兼容性感叹号图标 */}
                      {versionInfo.hasUpdate && (
                        <Typography.Text type="warning" style={{ marginLeft: 8 }}>{t('scrapers.hasUpdate')}</Typography.Text>
                      )}
                      {/* why：感叹号图标——运行时版本不兼容或下载校验失败时显示，
                             点击弹出详情 Modal，用户确认后消失，不影响任何 DB 数据。 */}
                      {(!loadCheck.ok || checkFailureMsg) && !checkDismissed && (
                        <Tooltip title={t('scrapers.checkIssueHint')}>
                          <ExclamationCircleFilled
                            onClick={() => setCheckModalOpen(true)}
                            style={{
                              color: loadCheck.globalSkip ? '#ff4d4f' : '#faad14',
                              fontSize: 18,
                              cursor: 'pointer',
                              marginLeft: 8,
                              flexShrink: 0,
                            }}
                          />
                        </Tooltip>
                      )}
                    </div>
                  )}
                  {/* 移动端：更新提示 + 感叹号图标显示在下一行 */}
                  {isMobile && (versionInfo.hasUpdate || ((!loadCheck.ok || checkFailureMsg) && !checkDismissed)) && (
                    <div className="flex items-center gap-3">
                      {versionInfo.hasUpdate && (
                        <Typography.Text type="warning">{t('scrapers.hasUpdate')}</Typography.Text>
                      )}
                      {(!loadCheck.ok || checkFailureMsg) && !checkDismissed && (
                        <Tooltip title={t('scrapers.checkIssueHint')}>
                          <ExclamationCircleFilled
                            onClick={() => setCheckModalOpen(true)}
                            style={{
                              color: loadCheck.globalSkip ? '#ff4d4f' : '#faad14',
                              fontSize: 18,
                              cursor: 'pointer',
                            }}
                          />
                        </Tooltip>
                      )}
                    </div>
                  )}
                </div>
              </Card>

              {/* 右侧：源操作按钮 —— 仅在 PC 端显示 */}
              {!isMobile && (
                <Dropdown
                  menu={{
                    items: [
                      {
                        key: 'reload',
                        label: t('scrapers.reloadCurrent'),
                        onClick: async () => {
                          try {
                            setLoading(true)
                            const res = await reloadScrapers()
                            messageApi.success(res.data?.message || t('scrapers.reloadSuccess'))
                            setTimeout(() => {
                              getInfo()
                              loadVersionInfo()
                            }, 2500)
                          } catch (error) {
                            messageApi.error(error.response?.data?.detail || t('scrapers.reloadFailed'))
                          } finally {
                            setLoading(false)
                          }
                        }
                      },
                      {
                        key: 'backup',
                        label: t('scrapers.backupCurrent'),
                        onClick: async () => {
                          try {
                            const res = await backupScrapers()
                            messageApi.success(res.data?.message || t('scrapers.backupSuccess'))
                          } catch (error) {
                            messageApi.error(error.response?.data?.detail || t('scrapers.backupFailed'))
                          }
                        }
                      },
                      {
                        key: 'restore',
                        label: t('scrapers.restoreFromBackup'),
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.restoreScraperTitle'),
                            content: t('scrapers.restoreScraperContent'),
                            okText: t('common.confirm'),
                            cancelText: t('common.cancel'),
                            onOk: async () => {
                              try {
                                const res = await restoreScrapers()
                                messageApi.success(res.data?.message || t('scrapers.restoreSuccess'))
                                setTimeout(() => {
                                  getInfo()
                                  loadVersionInfo()
                                }, 2500)
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.restoreFailed'))
                              }
                            },
                          })
                        }
                      },
                      { type: 'divider' },
                      {
                        key: 'deleteBackup',
                        label: t('scrapers.deleteBackup'),
                        danger: true,
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.deleteBackupTitle'),
                            content: t('scrapers.deleteBackupContent'),
                            okText: t('scrapers.confirmDelete'),
                            cancelText: t('common.cancel'),
                            okButtonProps: { danger: true },
                            onOk: async () => {
                              try {
                                const res = await deleteScraperBackup()
                                messageApi.success(res.data?.message || t('scrapers.deleteBackupSuccess'))
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.deleteBackupFailed'))
                              }
                            },
                          })
                        }
                      },
                      {
                        key: 'deleteCurrent',
                        label: t('scrapers.deleteCurrent'),
                        danger: true,
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.deleteCurrentTitle'),
                            content: t('scrapers.deleteCurrentContent'),
                            okText: t('scrapers.confirmDelete'),
                            cancelText: t('common.cancel'),
                            okButtonProps: { danger: true },
                            onOk: async () => {
                              try {
                                const res = await deleteCurrentScrapers()
                                messageApi.success(res.data?.message || t('scrapers.deleteSuccess'))
                                setTimeout(() => {
                                  getInfo()
                                  loadVersionInfo()
                                }, 2500)
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.deleteFailed'))
                              }
                            },
                          })
                        }
                      },
                      {
                        key: 'deleteAll',
                        label: t('scrapers.deleteAll'),
                        danger: true,
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.deleteAllTitle'),
                            content: t('scrapers.deleteAllContent'),
                            okText: t('scrapers.confirmDelete'),
                            cancelText: t('common.cancel'),
                            okButtonProps: { danger: true },
                            onOk: async () => {
                              try {
                                const res = await deleteAllScrapers()
                                messageApi.success(res.data?.message || t('scrapers.deleteSuccess'))
                                setTimeout(() => {
                                  getInfo()
                                  loadVersionInfo()
                                }, 2500)
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.deleteFailed'))
                              }
                            },
                          })
                        }
                      },
                    ]
                  }}
                >
                  <Button type="primary">{t('scrapers.sourceActions')}</Button>
                </Dropdown>
              )}
            </div>

          {/* 移动端：源操作按钮 */}
          {
            isMobile && (
              <div className="flex gap-2 flex-wrap mb-4">
                <Dropdown
                  menu={{
                    items: [
                      {
                        key: 'reload',
                        label: t('scrapers.reloadCurrent'),
                        onClick: async () => {
                          try {
                            setLoading(true)
                            const res = await reloadScrapers()
                            messageApi.success(res.data?.message || t('scrapers.reloadSuccess'))
                            setTimeout(() => {
                              getInfo()
                              loadVersionInfo()
                            }, 2500)
                          } catch (error) {
                            messageApi.error(error.response?.data?.detail || t('scrapers.reloadFailed'))
                          } finally {
                            setLoading(false)
                          }
                        }
                      },
                      {
                        key: 'backup',
                        label: t('scrapers.backupCurrent'),
                        onClick: async () => {
                          try {
                            const res = await backupScrapers()
                            messageApi.success(res.data?.message || t('scrapers.backupSuccess'))
                          } catch (error) {
                            messageApi.error(error.response?.data?.detail || t('scrapers.backupFailed'))
                          }
                        }
                      },
                      {
                        key: 'restore',
                        label: t('scrapers.restoreFromBackup'),
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.restoreScraperTitle'),
                            content: t('scrapers.restoreScraperContent'),
                            okText: t('common.confirm'),
                            cancelText: t('common.cancel'),
                            onOk: async () => {
                              try {
                                const res = await restoreScrapers()
                                messageApi.success(res.data?.message || t('scrapers.restoreSuccess'))
                                setTimeout(() => {
                                  getInfo()
                                  loadVersionInfo()
                                }, 2500)
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.restoreFailed'))
                              }
                            },
                          })
                        }
                      },
                      { type: 'divider' },
                      {
                        key: 'deleteBackup',
                        label: t('scrapers.deleteBackup'),
                        danger: true,
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.deleteBackupTitle'),
                            content: t('scrapers.deleteBackupContent'),
                            okText: t('scrapers.confirmDelete'),
                            cancelText: t('common.cancel'),
                            okButtonProps: { danger: true },
                            onOk: async () => {
                              try {
                                const res = await deleteScraperBackup()
                                messageApi.success(res.data?.message || t('scrapers.deleteBackupSuccess'))
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.deleteBackupFailed'))
                              }
                            },
                          })
                        }
                      },
                      {
                        key: 'deleteCurrent',
                        label: t('scrapers.deleteCurrent'),
                        danger: true,
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.deleteCurrentTitle'),
                            content: t('scrapers.deleteCurrentContent'),
                            okText: t('scrapers.confirmDelete'),
                            cancelText: t('common.cancel'),
                            okButtonProps: { danger: true },
                            onOk: async () => {
                              try {
                                const res = await deleteCurrentScrapers()
                                messageApi.success(res.data?.message || t('scrapers.deleteSuccess'))
                                setTimeout(() => {
                                  getInfo()
                                  loadVersionInfo()
                                }, 2500)
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.deleteFailed'))
                              }
                            },
                          })
                        }
                      },
                      {
                        key: 'deleteAll',
                        label: t('scrapers.deleteAll'),
                        danger: true,
                        onClick: () => {
                          modalApi.confirm({
                            title: t('scrapers.deleteAllTitle'),
                            content: t('scrapers.deleteAllContent'),
                            okText: t('scrapers.confirmDelete'),
                            cancelText: t('common.cancel'),
                            okButtonProps: { danger: true },
                            onOk: async () => {
                              try {
                                const res = await deleteAllScrapers()
                                messageApi.success(res.data?.message || t('scrapers.deleteSuccess'))
                                setTimeout(() => {
                                  getInfo()
                                  loadVersionInfo()
                                }, 2500)
                              } catch (error) {
                                messageApi.error(error.response?.data?.detail || t('scrapers.deleteFailed'))
                              }
                            },
                          })
                        }
                      },
                    ]
                  }}
                >
                  <Button type="primary" className="flex-1 min-w-0">{t('scrapers.sourceActions')}</Button>
                </Dropdown>
              </div>
            )
          }
        </div >
      </Card >

      {/* 弹幕搜索源卡片。why：同上，加 scraper-panel-card 磨砂透明化 */}
      < Card loading={loading} title={t('scrapers.danmakuSearchSource')} className="scraper-panel-card" >
        <DndContext
          sensors={sensors}
          collisionDetection={closestCorners}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
        >
          <SortableContext
            strategy={verticalListSortingStrategy}
            items={list.map(item => item.providerName)}
          >
            <List
              itemLayout="vertical"
              size="large"
              dataSource={list}
              renderItem={(item, index) => (
                <SortableItem
                  key={item.providerName}
                  item={item}
                  index={index}
                  biliUserinfo={biliUserinfo}
                  handleChangeStatus={() => handleChangeStatus(item)}
                  handleConfig={() => handleConfig(item)}
                />
              )}
            />
          </SortableContext>

        </DndContext>
      </Card >
      <Modal
        title={t('scrapers.configTitle', { name: setname })}
        open={open}
        onOk={handleSaveSingleScraper}
        confirmLoading={confirmLoading}
        cancelText={t('common.cancel')}
        okText={t('common.confirm')}
        onCancel={() => setOpen(false)}
        destroyOnClose // 确保每次打开时都重新渲染
        forceRender // 确保表单项在Modal打开时就存在
        width={isMobile ? '95%' : '600px'}
        centered
      >
        <Form form={form} layout="vertical">
          {/* 动态渲染字段（根据后端 _uiFieldOrder 配置，含 dandanplay/bilibili 的组件化字段） */}
          {renderDynamicFields(setname)}
        </Form>
      </Modal>
      <Modal
        title={t('scrapers.biliScanLogin')}
        open={biliLoginOpen}
        footer={null}
        onCancel={() => setBiliLoginOpen(false)}
        width={isMobile ? '90%' : '400px'}
        centered
      >
        <div className="text-center">
          <div className={`relative ${isMobile ? 'w-[150px] h-[150px]' : 'w-[200px] h-[200px]'} mx-auto mb-3`}>
            <QRCodeCanvas
              value={biliQrcode.url}
              size={isMobile ? 150 : 200}
              fgColor="#000"
              level="M"
            />

            {biliQrcodeStatus === 'expire' && (
              <div
                className="absolute left-0 top-0 w-full h-full p-3 flex items-center justify-center bg-black/80 cursor-pointer text-neutral-100"
                onClick={handleBiliQrcode}
              >
                {t('scrapers.qrcodeExpired')}
                <br />
                {t('scrapers.clickToRefresh')}
              </div>
            )}
            {biliQrcodeStatus === 'mobileConfirm' && (
              <div className="absolute left-0 top-0 w-full h-full p-3 flex items-center justify-center bg-black/80 text-neutral-100">
                {t('scrapers.scannedConfirm')}
                <br />
                {t('scrapers.confirmOnPhone')}
              </div>
            )}
            {biliQrcodeStatus === 'error' && (
              <div
                className="absolute left-0 top-0 w-full h-full p-3 flex items-center justify-center bg-black/80 cursor-pointer text-neutral-100"
                onClick={handleBiliQrcode}
              >
                {t('scrapers.pollFailed')}
                <br />
                {t('scrapers.clickToRefresh')}
              </div>
            )}
          </div>
          <div className={`mb-3 ${isMobile ? 'text-sm px-2' : ''}`}>{t('scrapers.scanQrcodeTip')}</div>
          <Button type="primary" danger onClick={cancelBiliLogin}>
            {t('scrapers.cancelLogin')}
          </Button>
        </div>
      </Modal>
      <Modal
        title={t('scrapers.disclaimer')}
        open={showDisclaimerModal}
        onOk={() => {
          setBiliQrcodeChecked(true)
          setShowDisclaimerModal(false)
        }}
        onCancel={() => setShowDisclaimerModal(false)}
        okText={t('scrapers.agree')}
        cancelText={t('common.cancel')}
      >
        <div className="text-sm text-left">
          {t('scrapers.disclaimerProvidedBy')}{' '}
          <a
            href="https://github.com/SocialSisterYi/bilibili-API-collect"
            target="_blank"
            rel="noopener noreferrer"
          >
            bilibili-API-collect
          </a>
          {t('scrapers.disclaimerContent')}
        </div>
      </Modal>

      {/* 版本日志弹窗 */}
      <Modal
        title={changelogModal.title}
        open={changelogModal.open}
        onCancel={() => setChangelogModal({ open: false, title: '', content: '' })}
        footer={null}
        width={isMobile ? '95%' : 520}
        centered
      >
        <div className="max-h-[60vh] overflow-y-auto">
          {changelogModal.content ? (
            <div className="text-sm leading-relaxed">
              <ReactMarkdown
                components={{
                  a: ({ href, children }) => (
                    <a href={href} target="_blank" rel="noopener noreferrer" className="text-blue-500 hover:text-blue-600 hover:underline">
                      {children}
                    </a>
                  ),
                  p: ({ children }) => <p className="my-1">{children}</p>,
                  ul: ({ children }) => <ul className="list-disc list-inside my-1 space-y-0.5">{children}</ul>,
                  ol: ({ children }) => <ol className="list-decimal list-inside my-1 space-y-0.5">{children}</ol>,
                  li: ({ children }) => <li className="ml-2">{children}</li>,
                  code: ({ children }) => (
                    <code className="bg-gray-200 dark:bg-gray-700 px-1 py-0.5 rounded text-sm font-mono">{children}</code>
                  ),
                  blockquote: ({ children }) => (
                    <blockquote className="border-l-4 border-blue-400 pl-3 py-1 my-2 bg-blue-50 dark:bg-blue-900/20 rounded-r text-sm">
                      {children}
                    </blockquote>
                  ),
                  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
                }}
              >
                {changelogModal.content
                  ? changelogModal.content.replace(/\r\n/g, '\n')
                  : ''}
              </ReactMarkdown>
            </div>
          ) : (
            <Typography.Text type="secondary">{t('scrapers.noVersionLog')}</Typography.Text>
          )}
        </div>
      </Modal>

      {/* 兼容性问题详情弹窗 — 感叹号图标点击触发 */}
      <Modal
        title={
          <span>
            <ExclamationCircleFilled
              style={{ color: loadCheck.globalSkip ? '#ff4d4f' : '#faad14', marginRight: 8 }}
            />
            {t('scrapers.checkIssueTitle')}
          </span>
        }
        open={checkModalOpen}
        onCancel={() => setCheckModalOpen(false)}
        footer={[
          <Button
            key="dismiss"
            type="primary"
            onClick={() => { setCheckDismissed(true); setCheckModalOpen(false) }}
          >
            {t('scrapers.checkIssueDismiss')}
          </Button>
        ]}
        width={isMobile ? '95%' : 480}
        centered
      >
        <div className="space-y-3 py-2">
          {/* 运行时加载被跳过的源 */}
          {!loadCheck.ok && (
            <div>
              <Typography.Text strong className="block mb-1.5">
                {t('scrapers.checkIssueLoadTitle')}
              </Typography.Text>
              {loadCheck.globalSkip ? (
                <div className="rounded-lg p-3 text-sm" style={{ backgroundColor: 'var(--color-hover)' }}>
                  {t('scrapers.loadCheckGlobal', { version: loadCheck.globalSkip })}
                </div>
              ) : (
                <div className="space-y-1">
                  {Object.entries(loadCheck.skipped).map(([name, ver]) => (
                    <div key={name} className="flex items-center gap-2 text-sm py-1 border-b last:border-b-0" style={{ borderColor: 'var(--color-border)' }}>
                      <ExclamationCircleFilled style={{ color: '#faad14', flexShrink: 0 }} />
                      {/* 值以数字开头是最低版本号；否则是后端给出的原因（如旧版搜索源不兼容），直接展示 */}
                      <span>{/^\d/.test(String(ver)) ? t('scrapers.loadCheckItem', { name, version: ver }) : `${name}：${ver}`}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
          {/* 最近一次下载/上传校验失败的原因 */}
          {checkFailureMsg && (
            <div>
              <Typography.Text strong className="block mb-1.5">
                {t('scrapers.checkIssueDownloadTitle')}
              </Typography.Text>
              <div className="rounded-lg p-3 text-sm" style={{ backgroundColor: 'var(--color-hover)', color: '#ff4d4f' }}>
                {checkFailureMsg}
              </div>
            </div>
          )}
        </div>
      </Modal>

      <Modal
        title={<><RobotOutlined /> {t('scrapers.aiRegexAssistant')}</>}
        open={aiRegexModalOpen}
        onCancel={() => { setAiRegexModalOpen(false); setAiRegexResult('') }}
        footer={null}
        destroyOnClose
        zIndex={1010}
      >
        <div className="space-y-4">
          <div>
            <div className="text-sm text-gray-600 mb-2">
              {t('scrapers.aiRegexDesc')}
            </div>
            <Input.TextArea
              value={aiRegexDesc}
              onChange={e => setAiRegexDesc(e.target.value)}
              placeholder={t('scrapers.aiRegexPlaceholder')}
              rows={3}
              onPressEnter={e => { if (!e.shiftKey) { e.preventDefault(); handleAiGenerate() } }}
            />
          </div>
          <div className="flex justify-end">
            <Button
              type="primary"
              icon={<RobotOutlined />}
              loading={aiRegexLoading}
              onClick={handleAiGenerate}
            >
              {t('scrapers.generate')}
            </Button>
          </div>
          {aiRegexResult && (
            <div>
              <div className="text-sm text-gray-600 mb-1">{t('scrapers.generateResult')}</div>
              <div className="bg-gray-50 border rounded p-3 font-mono text-sm break-all">
                {aiRegexResult}
              </div>
              <div className="flex justify-end mt-3">
                <Space>
                  <Button onClick={() => setAiRegexResult('')}>{t('scrapers.clear')}</Button>
                  <Button type="primary" onClick={handleApplyAiRegex}>
                    {t('scrapers.applyRule')}
                  </Button>
                </Space>
              </div>
            </div>
          )}
        </div>
      </Modal>
    </div >
  )
}
