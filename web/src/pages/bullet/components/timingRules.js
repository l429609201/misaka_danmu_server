export const timingRulesKey = 'danmakuTimingRules'

/** 比例校时以片尾时间差换算目标时长，不能折算为零或负时长。 */
export function validScaleDuration(duration, offset) {
  const target = duration + offset
  return Number.isFinite(duration) && duration > 0 && Number.isFinite(target) && target > 0
}

/** 清理表单空值；读取配置时也使用同一套校验，防止误覆盖损坏的数据。 */
export function normalizeTimingRule(rule, { allowMissingDuration = false } = {}) {
  const title = rule?.title?.trim()
  if (!title || !['fixed', 'scale'].includes(rule.mode) || !Number.isFinite(rule.offsetSeconds)) {
    throw new Error('无效的剧名、模式或偏移秒数')
  }
  const result = { title, mode: rule.mode, offsetSeconds: rule.offsetSeconds }
  for (const key of ['season', 'episode']) {
    if (rule[key] == null) continue
    if (!Number.isSafeInteger(rule[key]) || rule[key] < 0) throw new Error('季集编号须为非负整数')
    result[key] = rule[key]
  }
  const source = rule.source?.trim()
  if (source) result.source = source
  if (rule.mode === 'scale') {
    // 兼容未填写原片长的旧配置，仅允许回显后补录，不允许重新保存。
    if (allowMissingDuration && rule.sourceDurationSeconds == null) return result
    if (!validScaleDuration(rule.sourceDurationSeconds, rule.offsetSeconds)) throw new Error('原片长及调整后的片长都须为正有限数值')
    result.sourceDurationSeconds = rule.sourceDurationSeconds
  }
  return result
}

/** 未配置的键返回空字符串；格式异常不能视作空列表。 */
export function parseTimingRules(value) {
  if (value === '') return []
  if (typeof value !== 'string') throw new Error('规则配置须为字符串')
  const rules = JSON.parse(value)
  if (!Array.isArray(rules)) throw new Error('规则须为数组')
  return rules.map(rule => normalizeTimingRule(rule, { allowMissingDuration: true }))
}
