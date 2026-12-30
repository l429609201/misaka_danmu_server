import {
  Card,
  Form,
  Input,
  List,
  Modal,
  Switch,
  Tag,
  Tooltip,
  Tabs,
} from 'antd'
import { useEffect, useState } from 'react'
import {
  getMetaData,
  getProviderConfig,
  setMetaData,
  setProviderConfig,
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
  CheckCircleFilled,
  CloseCircleFilled,
  QuestionCircleFilled,
  ExclamationCircleFilled,
  MinusCircleFilled,
} from '@ant-design/icons'
import { useMessage } from '../../../MessageContext'
import { useTranslation } from 'react-i18next'
import {
  BangumiConfig,
  TMDBConfig,
  TVDBConfig,
  DoubanConfig,
  ImdbConfig,
  TraktConfig,
} from './MetadataSourceConfig'

const getStatusIcon = (statusCode) => {
  switch (statusCode) {
    case 'ok':
      return <CheckCircleFilled style={{ color: 'var(--color-green-400)', fontSize: 16 }} />
    case 'warning':
      return <ExclamationCircleFilled style={{ color: 'var(--color-orange-400)', fontSize: 16 }} />
    case 'error':
      return <CloseCircleFilled style={{ color: 'var(--color-red-400)', fontSize: 16 }} />
    case 'disabled':
      return <MinusCircleFilled style={{ color: 'var(--color-gray-400)', fontSize: 16 }} />
    case 'unconfigured':
    default:
      return <QuestionCircleFilled style={{ color: 'var(--color-gray-400)', fontSize: 16 }} />
  }
}

const SortableItem = ({ item, index, handleChangeStatus, onConfig }) => {
  const { t } = useTranslation()
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({
    // 修正：始终使用 providerName 作为唯一 ID
    id: item.providerName,
    data: {
      item,
      index,
    },
  })

  // 拖拽样式
  // 只保留必要的样式，移除会阻止滚动的touchAction
  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
    ...(isDragging && { cursor: 'grabbing' }),
  }

  return (
    <List.Item ref={setNodeRef} style={style} className="!border-0 !p-0 mb-3">
      <div
        {...attributes}
        {...listeners}
        // why: 加 metadata-sortable-item 类名，让壁纸/毛玻璃主题可用 !important 覆盖 inline style 实色背景
        className="metadata-sortable-item w-full rounded-xl border px-4 py-3 flex items-center justify-between transition-all hover:shadow-md"
        style={{ background: 'var(--color-card)', borderColor: 'var(--color-border)', cursor: isDragging ? 'grabbing' : 'grab' }}
      >
        <div className="flex items-center gap-2">
          <div style={{ cursor: 'grab' }}>
            <MyIcon icon="drag" size={24} />
          </div>
          <div>{item.providerName}</div>
        </div>
        <div
          className="flex items-center justify-around gap-3"
          onPointerDown={e => e.stopPropagation()}
          onMouseDown={e => e.stopPropagation()}
          onTouchStart={e => e.stopPropagation()}
        >
          {/* 状态图标：移到齿轮左边，hover 显示详细状态 */}
          <Tooltip title={item.status || t('metadata.notConfigured')} trigger={['click', 'hover']}>
            <span className="cursor-default">{getStatusIcon(item.statusCode)}</span>
          </Tooltip>
          {/* 配置按钮 */}
          <div onClick={onConfig} className="cursor-pointer">
            <MyIcon icon="setting" size={24} />
          </div>
          {item.providerName !== 'tmdb' ? (
            <Switch
              checked={item.isAuxSearchEnabled}
              checkedChildren={t('metadata.enabled')}
              unCheckedChildren={t('metadata.notEnabled')}
              onChange={handleChangeStatus}
            />
          ) : (
            <Switch
              checked
              checkedChildren={t('metadata.enabled')}
              disabled
            />
          )}
        </div>
      </div>
    </List.Item>
  )
}

export const Metadata = () => {
  const { t } = useTranslation()
  const [loading, setLoading] = useState(true)
  const [list, setList] = useState([])
  const [activeItem, setActiveItem] = useState(null)
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [selectedSource, setSelectedSource] = useState(null)
  const [form] = Form.useForm()
  const [confirmLoading, setConfirmLoading] = useState(false)
  const [configData, setConfigData] = useState(null)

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

  const fetchInfo = () => {
    setLoading(true)
    getMetaData()
      .then(res => {
        setList(res.data ?? [])
      })
      .finally(() => {
        setLoading(false)
      })
  }

  useEffect(fetchInfo, [])

  useEffect(() => {
    if (isModalOpen && selectedSource?.providerName) {
      // 重置表单以防显示旧数据
      form.resetFields()
      setConfigData(null)
      getProviderConfig({ providerName: selectedSource.providerName })
        .then(res => {
          setConfigData(res.data)
          const formValues = {
            ...res.data,
            useProxy: res.data.useProxy ?? true,
            logRawResponses: res.data.logRawResponses ?? false,
          }

          // IMDB特定配置
          if (selectedSource.providerName === 'imdb') {
            formValues.imdbUseApi = res.data.imdbUseApi ?? true
            formValues.imdbEnableFallback = res.data.imdbEnableFallback ?? true
          }

          // 旧配置可能存有空串，优先回显源声明的默认地址。
          for (const [key, field] of Object.entries(res.data.configurableFields || {})) {
            if (field.type === 'url' && !formValues[key] && field.default) formValues[key] = field.default
          }
          form.setFieldsValue(formValues)
        })
        .catch(() => {
          messageApi.error(t('metadata.getConfigFailed'))
        })
    }
  }, [isModalOpen, selectedSource, form, messageApi])

  const handleDragEnd = event => {
    const { active, over } = event

    // 拖拽无效或未改变位置
    if (!over || active.id === over.id) {
      setActiveItem(null)
      return
    }

    // 找到原位置和新位置
    const activeIndex = list.findIndex(
      item => item.providerName === active.data.current.item.providerName
    )
    const overIndex = list.findIndex(
      item => item.providerName === over.data.current.item.providerName
    )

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
      // 修正：只发送必要的字段，避免发送status等只读字段
      const payload = updatedList.map(item => ({
        providerName: item.providerName,
        isAuxSearchEnabled: item.isAuxSearchEnabled,
        displayOrder: item.displayOrder,
      }))
      setMetaData(payload)
      messageApi.success(
        t('metadata.sortUpdated', { name: movedItem.providerName, position: overIndex + 1 })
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
          isAuxSearchEnabled: !it.isAuxSearchEnabled,
        }
      } else {
        return it
      }
    })
    setList(newList)
    const payload = newList.map(item => ({
      providerName: item.providerName,
      isAuxSearchEnabled: item.isAuxSearchEnabled,
      displayOrder: item.displayOrder,
    }))
    setMetaData(payload)
  }

  const handleSaveSettings = async () => {
    try {
      setConfirmLoading(true)
      const values = await form.validateFields()

      // 收集动态字段（来自 configurableFields）
      const dynamicPayload = {}
      if (configData?.configurableFields) {
        for (const key of Object.keys(configData.configurableFields)) {
          if (values[key] !== undefined) {
            dynamicPayload[key] = values[key]
          }
        }
      }

      // 方案 B：统一一次请求保存全部表单字段；后端按源类 config_keys /
      // configurableFields 自动过滤，无关字段会被忽略。
      const providerName = selectedSource.providerName
      const payload = { ...values, ...dynamicPayload }
      if (providerName === 'bangumi') payload.authMode = values.authMode || 'token'
      if (providerName === 'imdb') {
        payload.imdbUseApi = values.imdbUseApi ?? true
        payload.imdbEnableFallback = values.imdbEnableFallback ?? true
      }
      // 去掉未填写的字段，避免把 undefined 写成空字符串覆盖已存值
      Object.keys(payload).forEach(k => payload[k] === undefined && delete payload[k])
      await setProviderConfig(providerName, payload)

      messageApi.success(t('metadata.saveSuccess'))
      setIsModalOpen(false)
      // 成功后刷新列表以更新状态
      fetchInfo()
    } catch (error) {
      messageApi.error(`${t('metadata.saveFailed')}: ${error.message || t('metadata.unknownError')}`)
    } finally {
      setConfirmLoading(false)
    }
  }

  return (
    <div className="my-6">
      {/* why：加 scraper-panel-card 类名，与弹幕搜索源卡片（Scrapers.jsx）使用同一套
          壁纸/玻璃主题强磨砂透明规则，保证两个标签页观感一致 */}
      <Card loading={loading} title={t('metadata.metadataSearchSource')} className="scraper-panel-card">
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
                  handleChangeStatus={() => handleChangeStatus(item)}
                  onConfig={() => {
                    setSelectedSource(item)
                    setIsModalOpen(true)
                  }}
                />
              )}
            />
          </SortableContext>

        </DndContext>
      </Card>
      <Modal
        title={t('metadata.configTitle', { name: selectedSource?.providerName })}
        open={isModalOpen}
        onOk={handleSaveSettings}
        onCancel={() => setIsModalOpen(false)}
        confirmLoading={confirmLoading}
        destroyOnClose
        forceRender
        width={700}
      >
        <Form
          form={form}
          layout="vertical"
          initialValues={{ useProxy: true, logRawResponses: false }}
        >
          <Tabs
            defaultActiveKey="general"
            items={[
              {
                key: 'general',
                label: t('metadata.generalConfig'),
                children: (
                  <div className="space-y-4">
                    <div className="my-4">
                      {t('metadata.fillConfigTip', { name: selectedSource?.providerName })}
                    </div>
                    <div className="flex items-center justify-start flex-wrap gap-2 mb-4">
                      <Form.Item
                        name="useProxy"
                        label={t('metadata.useProxy')}
                        valuePropName="checked"
                        className="min-w-[100px] shrink-0 !mb-0"
                      >
                        <Switch />
                      </Form.Item>
                      <div className="w-full text-gray-500">
                        {t('metadata.useProxyTip')}
                      </div>
                    </div>
                    <div className="flex items-center justify-start flex-wrap md:flex-nowrap gap-2 mb-4">
                      <Form.Item
                        name="logRawResponses"
                        label={t('metadata.recordRawResponse')}
                        valuePropName="checked"
                        className="min-w-[100px] shrink-0 !mb-0"
                      >
                        <Switch />
                      </Form.Item>
                      <div className="w-full text-gray-500">
                        {t('metadata.rawResponseTipPrefix')}
                        <code>config/logs/metadata_responses.log</code>{t('metadata.rawResponseTipSuffix')}
                      </div>
                    </div>
                  </div>
                ),
              },
              {
                key: 'source',
                label: t('metadata.sourceConfig'),
                children: (
                  <div className="py-4">
                    {selectedSource?.providerName === 'bangumi' && <BangumiConfig form={form} links={configData?.configLinks} />}
                    {selectedSource?.providerName === 'tmdb' && <TMDBConfig form={form} />}
                    {selectedSource?.providerName === 'tvdb' && <TVDBConfig form={form} />}
                    {selectedSource?.providerName === 'douban' && <DoubanConfig form={form} />}
                    {selectedSource?.providerName === 'imdb' && <ImdbConfig />}
                    {selectedSource?.providerName === 'trakt' && <TraktConfig form={form} />}
                    {/* 动态渲染源声明的配置字段，避免每增加一个源都新增专属组件。 */}
                    {configData?.configurableFields && Object.entries(configData.configurableFields).map(([key, fieldInfo]) => {
                      // 专用表单已经注册这两个字段，不能再渲染另一组开关。
                      if (selectedSource?.providerName === 'imdb' && ['imdbUseApi', 'imdbEnableFallback'].includes(key)) return null
                      const config = Array.isArray(fieldInfo)
                        ? { label: fieldInfo[0], type: fieldInfo[1] || 'string', tooltip: fieldInfo[2] || '' }
                        : { type: 'string', tooltip: '', required: false, ...fieldInfo }

                      if (config.labelKey) config.label = t(config.labelKey)
                      if (config.tooltipKey) config.tooltip = t(config.tooltipKey)
                      if (config.type === 'boolean') {
                        return (
                          <div key={key} className="flex items-center justify-start flex-wrap md:flex-nowrap gap-2 mb-4">
                            <Form.Item
                              name={key}
                              label={config.label}
                              valuePropName="checked"
                              className="min-w-[100px] shrink-0 !mb-0"
                            >
                              <Switch />
                            </Form.Item>
                            {config.tooltip && <div className="w-full text-gray-500">{config.tooltip}</div>}
                          </div>
                        )
                      }

                      if (!['string', 'url', 'password'].includes(config.type)) return null
                      const input = config.type === 'password'
                        ? <Input.Password placeholder={config.placeholder} />
                        // 多镜像地址是逗号分隔的字符串，不能按单个 URL 校验。
                        : <Input type={config.type === 'url' && !config.multiple ? 'url' : 'text'} placeholder={config.placeholder ?? (config.type === 'url' ? config.default : undefined)} />

                      return (
                        <Form.Item
                          key={key}
                          name={key}
                          label={config.label}
                          tooltip={config.tooltip}
                          rules={config.required ? [{ required: true, message: `请输入${config.label || key}` }] : []}
                        >
                          {input}
                        </Form.Item>
                      )
                    })}
                    {!['bangumi', 'tmdb', 'tvdb', 'douban', 'imdb', 'trakt'].includes(selectedSource?.providerName)
                      && !configData?.configurableFields && (
                      <div className="text-gray-500 text-center py-8">
                        {t('metadata.noSpecificConfig')}
                      </div>
                    )}
                  </div>
                ),
              },
            ]}
          />
        </Form>
      </Modal>
    </div>
  )
}
