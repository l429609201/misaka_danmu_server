/**
 * 桌面端当前任务状态指示器
 * 显示：正在运行的任务数量 + 第一个任务标题（如果有）
 * 点击跳转到任务管理器页面
 * 折叠状态：只显示图标和数字徽章
 */
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { useAtomValue } from 'jotai'
import { sidebarCollapsedAtom } from '../../store/index.js'
import { useTaskStatusSSE } from '@/hooks/useTaskStatusSSE'
import { MyIcon } from '@/components/MyIcon'

export const TaskStatusIndicator = () => {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { data } = useTaskStatusSSE()
  const collapsed = useAtomValue(sidebarCollapsedAtom)

  const runningCount = data.running?.length || 0
  const pendingCount = data.pendingCount || 0
  const firstTask = data.running?.[0]

  // 有任务时显示蓝色高亮，无任务时显示灰色静默状态
  const hasRunning = runningCount > 0
  const statusColor = hasRunning ? 'text-blue-500' : 'text-gray-400 dark:text-gray-600'

  // 折叠状态：只显示图标，用数字徽章表示任务数
  if (collapsed) {
    return (
      <div
        onClick={() => navigate('/task')}
        className="relative cursor-pointer transition-all hover:bg-black/[0.06] dark:hover:bg-white/[0.1] rounded-lg flex items-center justify-center"
        style={{
          width: 40,
          height: 40,
          userSelect: 'none',
        }}
      >
        <MyIcon icon="renwu" size={20} className={statusColor} />
        {hasRunning && (
          <div
            className="absolute -top-1 -right-1 bg-blue-500 text-white rounded-full text-xs font-bold flex items-center justify-center"
            style={{
              minWidth: 18,
              height: 18,
              padding: '0 4px',
              fontSize: 10,
            }}
          >
            {runningCount}
          </div>
        )}
      </div>
    )
  }

  // 展开状态：显示完整信息
  return (
    <div
      onClick={() => navigate('/task')}
      className="bg-black/[0.03] dark:bg-white/[0.06] cursor-pointer transition-all hover:bg-black/[0.06] dark:hover:bg-white/[0.1]"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 4,
        padding: '6px 10px',
        borderRadius: 6,
        border: '1px solid color-mix(in srgb, var(--color-primary) 30%, transparent)',
        userSelect: 'none',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600 }}>
        <MyIcon icon="renwu" size={14} className={statusColor} />
        <span className="text-gray-700 dark:text-gray-300">
          {hasRunning ? (
            <>
              {t('taskStatusIndicator.running')}: {runningCount}
              {pendingCount > 0 && ` (+${pendingCount})`}
            </>
          ) : (
            t('taskStatusIndicator.idle')
          )}
        </span>
      </div>
      {firstTask && (
        <div
          className="text-gray-600 dark:text-gray-400 truncate"
          style={{ fontSize: 11, maxWidth: 120 }}
          title={firstTask.title}
        >
          {firstTask.title}
        </div>
      )}
    </div>
  )
}
