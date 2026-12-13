/**
 * 桌面端当前任务状态指示器
 * 显示：正在运行的任务数量 + 第一个任务标题（如果有）
 * 点击跳转到任务管理器页面
 */
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { useTaskStatusSSE } from '@/hooks/useTaskStatusSSE'
import { MyIcon } from '@/components/MyIcon'

export const TaskStatusIndicator = () => {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { data } = useTaskStatusSSE()

  const runningCount = data.running?.length || 0
  const firstTask = data.running?.[0]

  // 没有运行中的任务时不显示
  if (runningCount === 0) return null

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
        <MyIcon icon="renwu" size={14} className="text-blue-500" />
        <span className="text-gray-700 dark:text-gray-300">
          {t('taskStatusIndicator.running')}: {runningCount}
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
