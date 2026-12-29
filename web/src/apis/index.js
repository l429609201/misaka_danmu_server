import api from './fetch'

const toUrlEncodedForm = data => {
  const form = new URLSearchParams()
  Object.entries(data || {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null) {
      form.append(key, value)
    }
  })
  return form
}


/** 获取应用版本号 */
export const getVersion = () => api.get('/api/ui/version')

/** 检查应用更新 */
export const checkAppUpdate = (forceRefresh = false) =>
  api.get(`/api/ui/version/check?force_refresh=${forceRefresh}`)

/** 获取历史版本列表 */
export const getReleaseHistory = (limit = 10) =>
  api.get(`/api/ui/version/releases?limit=${limit}`)

/** 获取 Docker 状态 */
export const getDockerStatus = () => api.get('/api/ui/docker/status')
export const getNativeStatus = () => api.get('/api/ui/config/native/status')

/** 获取容器资源使用统计 */
export const getDockerStats = () => api.get('/api/ui/docker/stats')

/** 重启服务 */
export const restartService = () => api.post('/api/ui/restart')

/** -------------------------------------------------用户相关开始------------------------------------------------- */
/** 登录 */
export const login = data =>
  api.post('/api/ui/auth/token', toUrlEncodedForm(data), {
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  })

/** 白名单自动登录 */
export const autoLogin = () => api.post('/api/ui/auth/auto-login')

/** 退出登录 */
export const logout = () => api.post('/api/ui/auth/logout')

/** 获取用户信息 */
export const getUserInfo = (options = {}) =>
  api.get('/api/ui/auth/users/me', null, {
    ...options,
  })

/** 修改密码 */
export const changePassword = data =>
  api.put(
    '/api/ui/auth/users/me/password',
    JSON.stringify({
      oldPassword: data.oldPassword,
      newPassword: data.newPassword,
    })
  )

/** 获取当前用户所有会话 */
export const getUserSessions = () => api.get('/api/ui/auth/sessions')

/** 踢出指定会话 */
export const revokeSession = sessionId =>
  api.delete(`/api/ui/auth/sessions/${sessionId}`)

/** 踢出所有其他会话 */
export const revokeOtherSessions = () =>
  api.delete('/api/ui/auth/sessions/others/all')

/** ---------------------------------------------------MFA 相关------------------------------------------------ */
/** 获取 MFA 状态 */
export const getMfaStatus = () => api.get('/api/ui/auth/mfa/status')
/** 生成 TOTP 密钥 */
export const setupTotp = () => api.post('/api/ui/auth/mfa/totp/setup')
/** 确认 TOTP 设置 */
export const verifyTotpSetup = data =>
  api.post('/api/ui/auth/mfa/totp/verify-setup', data)
/** 关闭 TOTP */
export const disableTotp = data =>
  api.post('/api/ui/auth/mfa/totp/disable', data)
/** 统一 MFA 验证（签发 JWT） */
export const mfaVerify = data =>
  api.post('/api/ui/auth/mfa/verify', toUrlEncodedForm(data), {
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  })
/** 生成 PassKey 注册选项 */
export const getPasskeyRegisterOptions = () =>
  api.post('/api/ui/auth/mfa/passkey/register/options')
/** 验证 PassKey 注册 */
export const verifyPasskeyRegister = data =>
  api.post('/api/ui/auth/mfa/passkey/register/verify', data)
/** 生成 PassKey 认证选项（MFA 流程） */
export const getPasskeyAuthOptions = (username = '') =>
  api.post(`/api/ui/auth/mfa/passkey/authenticate/options?username=${encodeURIComponent(username)}`)
/** 重命名 PassKey */
export const renamePasskey = (passkeyId, data) =>
  api.put(`/api/ui/auth/mfa/passkey/${passkeyId}/rename`, data)
/** 删除 PassKey */
export const deletePasskey = passkeyId =>
  api.delete(`/api/ui/auth/mfa/passkey/${passkeyId}`)
/** PassKey 无密码登录 - 获取选项 */
export const getPasskeyLoginOptions = () =>
  api.post('/api/ui/auth/mfa/passkey/login/options')
/** PassKey 无密码登录 - 验证 */
export const verifyPasskeyLogin = data =>
  api.post('/api/ui/auth/mfa/passkey/login/verify', toUrlEncodedForm(data), {
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  })

/** ---------------------------------------------------首页接口------------------------------------------------ */
/** 获取日志 */
export const getLogs = (options = {}) =>
  api.get('/api/ui/logs', null, {
    ...options,
  })

/** 获取日志文件列表 */
export const getLogFiles = () => api.get('/api/ui/logs/files')

/** 获取指定日志文件内容（支持后端关键词过滤 + 分页偏移） */
export const getLogFileContent = (filename, { tail = 200, keyword = '', offset = 0 } = {}) =>
  api.get(`/api/ui/logs/files/${encodeURIComponent(filename)}`, { tail, keyword, offset })

/** 匹配测试 */
export const getMatchTest = data =>
  api.post(
    `/api/v1/${data.apiToken}/match`,
    JSON.stringify({ fileName: data.fileName })
  )

/** 搜索分集测试 */
export const searchEpisodesTest = data =>
  api.get(
    `/api/v1/${data.apiToken}/search/episodes?anime=${encodeURIComponent(data.anime)}${data.episode ? `&episode=${encodeURIComponent(data.episode)}` : ''}`
  )

/** 搜索作品测试 */
export const searchAnimeTest = data =>
  api.get(
    `/api/v1/${data.apiToken}/search/anime?keyword=${encodeURIComponent(data.keyword)}`
  )

/** 番剧详情测试 */
export const getBangumiDetailTest = data =>
  api.get(`/api/v1/${data.apiToken}/bangumi/${data.bangumiId}`)

/** 弹幕获取测试 */
export const getCommentTest = data => {
  const params = new URLSearchParams()
  if (data.asyncMode) params.append('async', '1')
  if (data.chConvert != null && data.chConvert !== 0) params.append('chConvert', data.chConvert)
  if (data.withRelated === false) params.append('withRelated', 'false')
  const query = params.toString()
  return api.get(`/api/v1/${data.apiToken}/comment/${data.episodeId}${query ? `?${query}` : ''}`)
}

/** 弹幕异步任务轮询测试 */
export const pollTaskCommentTest = data =>
  api.get(`/api/v1/${data.apiToken}/taskcomment/${data.taskId}`)

/** 文件名识别测试 */
export const parseFilenameTest = data =>
  api.post('/api/ui/tools/parse-filename', { fileName: data.fileName })

/** 清除搜索缓存 */
export const clearSearchCache = () => api.post('/api/ui/cache/clear')

/** 搜索结果 */
export const getSearchResult = (data, onProgress) => {
  const params = {
    keyword: data.keyword,
    page: data.page || 1,
    pageSize: data.pageSize || 10,
  }
  // 添加可选的过滤参数
  if (data.typeFilter && data.typeFilter !== 'all') {
    params.typeFilter = data.typeFilter
  }
  if (data.yearFilter && data.yearFilter !== 'all') {
    params.yearFilter = data.yearFilter
  }
  if (data.providerFilter && data.providerFilter !== 'all') {
    params.providerFilter = data.providerFilter
  }
  if (data.titleFilter) {
    params.titleFilter = data.titleFilter
  }
  return api.get(
    '/api/ui/search/provider',
    params,
    {
      onDownloadProgress: onProgress,
    }
  )
}

/** 导入弹幕  */
export const importDanmu = data => api.post('/api/ui/import', data)

/** 编辑导入获取集 */
export const getEditEpisodes = data => api.get('/api/ui/search/episodes', data)
/** 获取已存在集数 */
export const getInLibraryEpisodes = data =>
  api.get('/api/ui/library/episodes-by-title', {
    title: data.title,
    season: data.season,
  })

/** 提交编辑导入 */
export const importEdit = data => api.post('/api/ui/import/edited', data)

/** 预览集数偏移效果 */
export const previewEpisodeOffset = data => api.post('/api/ui/import/preview-offset', data)

/** 搜索tmdb */
export const getTmdbSearch = data =>
  api.get(
    `/api/ui/metadata/tmdb/search?keyword=${encodeURIComponent(data.keyword)}&mediaType=${data.mediaType}`
  )
/** 搜索tvdb */
export const getTvdbSearch = data =>
  api.get(
    `/api/ui/metadata/tvdb/search?keyword=${encodeURIComponent(data.keyword)}&mediaType=${data.mediaType}`
  )
/** 搜索tmdb剧集组 */
export const getEgidSearch = data =>
  api.post(`/api/ui/metadata/tmdb/actions/get_episode_groups`, {
    tmdbId: data.tmdbId,
  })

/** 查看所有分集 */
export const getAllEpisode = data =>
  api.post(`/api/ui/metadata/tmdb/actions/get_all_episodes`, {
    egid: data.egid,
    tmdbId: data.tmdbId,
  })

/** 获取本地剧集组JSON（支持URL和本地路径） */
export const fetchLocalEpisodeGroupUrl = data =>
  api.post(`/api/ui/local-episode-group/fetch`, { url: data.url })

/** 应用本地剧集组映射 */
export const applyLocalEpisodeGroup = data =>
  api.post(`/api/ui/local-episode-group/apply`, {
    tmdbId: data.tmdbId,
    localEpisodeGroup: data.localEpisodeGroup,
  })

/** 获取已保存的剧集组详情（从数据库读取） */
export const getEpisodeGroupDetail = (groupId) =>
  api.get(`/api/ui/local-episode-group/detail?groupId=${encodeURIComponent(groupId)}`)

/** 搜索BGM */
export const getBgmSearch = data =>
  api.get(
    `/api/ui/metadata/bangumi/search?keyword=${encodeURIComponent(data.keyword)}`
  )

/** 豆瓣搜索 */
export const getDoubanSearch = data =>
  api.get(
    `/api/ui/metadata/douban/search?keyword=${encodeURIComponent(data.keyword)}`
  )
/** imdb搜索 */
export const getImdbSearch = data =>
  api.get(
    `/api/ui/metadata/imdb/search?keyword=${encodeURIComponent(data.keyword)}&mediaType=${data.mediaType}`
  )

/** ---------------------------------------------------任务相关开始------------------------------------------------ */
/** 任务列表 */
export const getTaskList = data => api.get('/api/ui/tasks', data)
/** 任务详情 */
export const getTaskDetail = taskId => api.get(`/api/ui/tasks/${encodeURIComponent(taskId)}`)
/** 暂停任务 */
export const pauseTask = data => api.post(`/api/ui/tasks/${data.taskId}/pause`)
/** 继续任务 */
export const resumeTask = data =>
  api.post(`/api/ui/tasks/${data.taskId}/resume`)
/** 删除任务 */
export const deleteTask = data => api.delete(`/api/ui/tasks/${data.taskId}`, { params: { force: data.force || false } })
/** 中止任务 */
export const stopTask = data => api.post(`/api/ui/tasks/${data.taskId}/abort`, { force: data.force || false })
/** 重试失败任务 */
export const retryTask = data => api.post(`/api/ui/tasks/${data.taskId}/retry`)
/** 定时任务列表 */
export const getScheduledTaskList = data =>
  api.get('/api/ui/scheduled-tasks', data)
/** 添加定时任务 */
export const addScheduledTask = data =>
  api.post('/api/ui/scheduled-tasks', data)
/** 编辑定时任务 */
export const editScheduledTask = data =>
  api.put(`/api/ui/scheduled-tasks/${data.id}`, data)
/** 删除定时任务 */
export const deleteScheduledTask = data =>
  api.delete(`/api/ui/scheduled-tasks/${data.id}`)
/** 运行任务 */
export const runTask = data =>
  api.post(`/api/ui/scheduled-tasks/${data.id}/run`)

/** 获取可用的定时任务类型 */
export const getAvailableScheduledJobs = () =>
  api.get('/api/ui/scheduled-tasks/available-jobs')

/** 获取定时任务绑定的数据源列表 */
export const getTaskBindings = (taskId) =>
  api.get(`/api/ui/scheduled-tasks/${taskId}/bindings`)

/** 添加数据源绑定到定时任务（支持批量） */
export const addTaskBindings = (taskId, sourceIds) =>
  api.post(`/api/ui/scheduled-tasks/${taskId}/bindings`, { sourceIds })

/** 移除定时任务的数据源绑定（支持批量或全部清除） */
export const removeTaskBindings = (taskId, sourceIds = null) =>
  api.delete(`/api/ui/scheduled-tasks/${taskId}/bindings`, { data: { sourceIds } })

/** 获取数据源绑定的定时任务列表 */
export const getSourceTaskBindings = (sourceId) =>
  api.get(`/api/ui/sources/${sourceId}/task-bindings`)

/** 获取流控状态 */
export const getRateLimitStatus = () => api.get('/api/ui/rate-limit/status')

/** ---------------------------------------------------token相关开始------------------------------------------------ */
/** 获取token列表 */
export const getTokenList = () => api.get('/api/ui/tokens')
/** 增加token */
export const addToken = data => api.post('/api/ui/tokens', data)
/** 获取UA过滤模式 */
export const getUaMode = () => api.get('/api/ui/config/uaFilterMode')
/** 设置UA过滤模式 */
export const setUaMode = data => api.put('/api/ui/config/uaFilterMode', data)
/** 获取自定义域名 */
export const getCustomDomain = () => api.get('/api/ui/config/custom_api_domain')
/** 设置自定义域名 */
export const setCustomDomain = data =>
  api.put('/api/ui/config/custom_api_domain', data)
/** token请求日志 */
export const getTokenLog = data =>
  api.get(`/api/ui/tokens/${data.tokenId}/logs`)
/** 切换token可用状态 */
export const toggleTokenStatus = data =>
  api.put(`api/ui/tokens/${data.tokenId}/toggle`)
/** 删除token */
export const deleteToken = data => api.delete(`/api/ui/tokens/${data.tokenId}`)
/** 编辑token */
export const editToken = data => api.put(`/api/ui/tokens/${data.id}`, data)
/** 重置token调用次数 */
export const resetTokenCounter = data =>
  api.post(`/api/ui/tokens/${data.id}/reset`)
/** 获取ua规则 */
export const getUaRules = () => api.get('/api/ui/ua-rules')
/** 添加ua规则 */
export const addUaRule = data => api.post('/api/ui/ua-rules', data)
/** 删除ua规则 */
export const deleteUaRule = data => api.delete(`/api/ui/ua-rules/${data.id}`)

/** 弹幕输出控制 单源输出总数 */
export const getDanmuOutputTotal = () =>
  api.get('/api/ui/config/danmakuOutputLimitPerSource')

export const setDanmuOutputTotal = data =>
  api.put('/api/ui/config/danmakuOutputLimitPerSource', data)
/** 弹幕输出控制 合并输出开关 */
export const getDanmakuMergeOutputEnabled = () =>
  api.get('/api/ui/config/danmakuMergeOutputEnabled')
/** 弹幕输出控制 合并输出开关 */
export const setDanmakuMergeOutputEnabled = data =>
  api.put('/api/ui/config/danmakuMergeOutputEnabled', data)
/** 弹幕输出配置 简繁转换 */
export const getDanmakuChConvert = () =>
  api.get('/api/ui/config/danmakuChConvert')
/** 弹幕输出配置 简繁转换 */
export const setDanmakuChConvert = data =>
  api.put('/api/ui/config/danmakuChConvert', data)
/** 弹幕输出配置 简繁转换优先级 */
export const getDanmakuChConvertPriority = () =>
  api.get('/api/ui/config/danmakuChConvertPriority')
/** 弹幕输出配置 简繁转换优先级 */
export const setDanmakuChConvertPriority = data =>
  api.put('/api/ui/config/danmakuChConvertPriority', data)
/** 弹幕输出配置 顶部弹幕转换目标（none/bottom/scroll） */
export const getDanmakuTopConvertTo = () =>
  api.get('/api/ui/config/danmakuTopConvertTo')
/** 弹幕输出配置 顶部弹幕转换目标 */
export const setDanmakuTopConvertTo = data =>
  api.put('/api/ui/config/danmakuTopConvertTo', data)
/** 弹幕输出配置 底部弹幕转换目标（none/top/scroll） */
export const getDanmakuBottomConvertTo = () =>
  api.get('/api/ui/config/danmakuBottomConvertTo')
/** 弹幕输出配置 底部弹幕转换目标 */
export const setDanmakuBottomConvertTo = data =>
  api.put('/api/ui/config/danmakuBottomConvertTo', data)
/** 弹幕输出配置 输出点赞状态开关 */
export const getDanmakuLikesOutputEnabled = () =>
  api.get('/api/ui/config/danmakuLikesOutputEnabled')
/** 弹幕输出配置 输出点赞状态开关 */
export const setDanmakuLikesOutputEnabled = data =>
  api.put('/api/ui/config/danmakuLikesOutputEnabled', data)
/** 弹幕输出配置 点赞显示样式 */
export const getDanmakuLikesStyle = () =>
  api.get('/api/ui/config/danmakuLikesStyle')
/** 弹幕输出配置 点赞显示样式 */
export const setDanmakuLikesStyle = data =>
  api.put('/api/ui/config/danmakuLikesStyle', data)
/** 弹幕存储配置 获取点赞开关 */
export const getDanmakuLikesFetchEnabled = () =>
  api.get('/api/ui/config/danmakuLikesFetchEnabled')
/** 弹幕存储配置 获取点赞开关 */
export const setDanmakuLikesFetchEnabled = data =>
  api.put('/api/ui/config/danmakuLikesFetchEnabled', data)
/** 弹幕存储配置 来源标签压缩开关 */
export const getDanmakuSourceTagEnabled = () =>
  api.get('/api/ui/config/danmakuSourceTagEnabled')
/** 弹幕存储配置 来源标签压缩开关 */
export const setDanmakuSourceTagEnabled = data =>
  api.put('/api/ui/config/danmakuSourceTagEnabled', data)
/** 弹幕存储配置 来源标签别名 */
export const getDanmakuSourceTagAlias = () =>
  api.get('/api/ui/config/danmakuSourceTagAlias')
/** 弹幕存储配置 来源标签别名 */
export const setDanmakuSourceTagAlias = data =>
  api.put('/api/ui/config/danmakuSourceTagAlias', data)
/** 弹幕输出配置 随机颜色模式 */
export const getDanmakuRandomColorMode = () =>
  api.get('/api/ui/config/danmakuRandomColorMode')
/** 弹幕输出配置 随机颜色模式 */
export const setDanmakuRandomColorMode = data =>
  api.put('/api/ui/config/danmakuRandomColorMode', data)
/** 弹幕输出配置 随机颜色色板 */
export const getDanmakuRandomColorPalette = () =>
  api.get('/api/ui/config/danmakuRandomColorPalette')
/** 弹幕输出配置 随机颜色色板 */
export const setDanmakuRandomColorPalette = data =>
  api.put('/api/ui/config/danmakuRandomColorPalette', data)
/** 弹幕输出配置 黑名单开关 */
export const getDanmakuBlacklistEnabled = () =>
  api.get('/api/ui/config/danmakuBlacklistEnabled')
/** 弹幕输出配置 黑名单开关 */
export const setDanmakuBlacklistEnabled = data =>
  api.put('/api/ui/config/danmakuBlacklistEnabled', data)
/** 弹幕输出配置 黑名单规则 */
export const getDanmakuBlacklistPatterns = () =>
  api.get('/api/ui/config/danmakuBlacklistPatterns')
/** 弹幕输出配置 黑名单规则 */
export const setDanmakuBlacklistPatterns = data =>
  api.put('/api/ui/config/danmakuBlacklistPatterns', data)

/** 获取匹配后备机制状态 */
export const getMatchFallback = () =>
  api.get('/api/ui/config/matchFallbackEnabled')
/** 设置匹配后备机制状态 */
export const setMatchFallback = data =>
  api.put('/api/ui/config/matchFallbackEnabled', data)

/** 获取匹配后备黑名单 */
export const getMatchFallbackBlacklist = () =>
  api.get('/api/ui/config/matchFallbackBlacklist')
/** 设置匹配后备黑名单 */
export const setMatchFallbackBlacklist = data =>
  api.put('/api/ui/config/matchFallbackBlacklist', data)

/** 获取自定义弹幕路径配置 */
export const getCustomDanmakuPath = () =>
  api.get('/api/ui/config/customDanmakuPath')
/** 设置自定义弹幕路径配置 */
export const setCustomDanmakuPath = data =>
  api.put('/api/ui/config/customDanmakuPath', data)

/** 获取匹配后备Token配置 */
export const getMatchFallbackTokens = () =>
  api.get('/api/ui/config/matchFallbackTokens')
/** 设置匹配后备Token配置 */
export const setMatchFallbackTokens = data =>
  api.put('/api/ui/config/matchFallbackTokens', data)

/** 获取外联海报模式Token授权配置 */
export const getPosterProxyTokens = () =>
  api.get('/api/ui/config/posterProxyTokens')
/** 设置外联海报模式Token授权配置 */
export const setPosterProxyTokens = data =>
  api.put('/api/ui/config/posterProxyTokens', data)

/** 获取后备搜索状态 */
export const getSearchFallback = () =>
  api.get('/api/ui/config/searchFallbackEnabled')
/** 设置后备搜索状态 */
export const setSearchFallback = data =>
  api.put('/api/ui/config/searchFallbackEnabled', data)

/** ---------------------------------------------- webhook ----------------------------------------------*/
/** 获取webhook apikey */
export const getWebhookApikey = () => api.get('/api/ui/config/webhookApiKey')
/** 刷新webhookapi key */
export const refreshWebhookApikey = () =>
  api.post('/api/ui/config/webhookApiKey/regenerate')
/** 获取webhook 域名 */
export const getWebhookDomain = () =>
  api.get('/api/ui/config/webhook_custom_domain')
/** 设置webhook自定义域名 */
export const setWebhookDomain = data =>
  api.put('/api/ui/config/webhook_custom_domain', data)
/** webhook可用服务 */
export const getWebhookServices = () => api.get('/api/ui/webhooks/available')
/** 获取webhook设置 */
export const getWebhookSettings = () => api.get('/api/ui/settings/webhook')
/** 设置webhook设置 */
export const setWebhookSettings = data =>
  api.put('/api/ui/settings/webhook', data)
/** 获取webhook任务列表 */
export const getWebhookTasks = data => api.get('/api/ui/webhook-tasks', data)
/** 批量删除webhook任务 */
export const deleteWebhookTasks = data =>
  api.post('/api/ui/webhook-tasks/delete-bulk', data)
/** 清空所有webhook任务 */
export const clearAllWebhookTasks = () =>
  api.delete('/api/ui/webhook-tasks/clear-all')
/** 立即执行webhook任务 */
export const runWebhookTasksNow = data =>
  api.post('/api/ui/webhook-tasks/run-now', data)

/** ---------------------------------------------- Bangumi  ----------------------------------------------*/
/** 获取bangumi api配置 */
export const getBangumiConfig = () => api.get('/api/ui/config/provider/bangumi')
/** 查询 bangumi-data 离线索引状态（库内条数） */
export const getBangumiDataStatus = () =>
  api.get('/api/ui/bangumi-data/status')
/** 手动触发 bangumi-data 离线索引同步 */
export const syncBangumiData = () =>
  api.post('/api/ui/bangumi-data/sync')
/** 清除 bangumi-data 离线索引数据 */
export const clearBangumiData = () =>
  api.post('/api/ui/bangumi-data/clear')
/** 通用 OAuth：平台差异由服务端注册的提供方处理。 */
export const getOAuthStatus = provider =>
  api.get(`/api/ui/oauth/${encodeURIComponent(provider)}/status`)
export const getOAuthAuthorizeUrl = (provider, data) =>
  api.post(`/api/ui/oauth/${encodeURIComponent(provider)}/authorize`, data)
export const exchangeOAuth = (provider, data) =>
  api.post(`/api/ui/oauth/${encodeURIComponent(provider)}/exchange`, data)
export const revokeOAuth = provider =>
  api.delete(`/api/ui/oauth/${encodeURIComponent(provider)}`)
export const refreshOAuth = provider =>
  api.post(`/api/ui/oauth/${encodeURIComponent(provider)}/refresh`)

/** ------------------------------------------ 豆瓣、tmdb、tvdb配置、代理------------------------------------------  */
/** 获取tmdb配置 */
export const getTmdbConfig = () => api.get('/api/ui/config/provider/tmdb')
/** 获取豆瓣配置 */
export const getDoubanConfig = () => api.get('/api/ui/config/provider/douban')
/** 获取tvdb配置 */
export const getTvdbConfig = () => api.get('/api/ui/config/provider/tvdb')

/** 获取代理配置 */
export const getProxyConfig = () => api.get('/api/ui/config/proxy')
/** 设置代理配置 */
export const setProxyConfig = data => api.put('/api/ui/config/proxy', data)

/** 测试代理连接 */
export const testProxy = data => api.post('/api/ui/proxy/test', data)

/** 单独测试某个域名的速度 / DNS 解析 */
export const testSingleTarget = data => api.post('/api/ui/proxy/test-single', data)

/** 获取受信任的反向代理IP */
export const getTrustedProxiesConfig = () =>
  api.get('/api/ui/config/trustedProxies')
/** 设置受信任的反向代理IP */
export const setTrustedProxiesConfig = data =>
  api.put('/api/ui/config/trustedProxies', data)
/** ---------------------------------------------- 搜索源配置----------------------------------------------  */
/** 获取刮削器配置 */
export const getScrapers = () => api.get('/api/ui/scrapers')
/** 保存刮削器状态（排序/开启状态） */
export const setScrapers = data => api.put('/api/ui/scrapers', data)
/** 设置单个刮削器配置 */
export const setSingleScraper = data =>
  api.put(`/api/ui/scrapers/${data.name}/config`, data)
/** 获取单个刮削器配置 */
export const getSingleScraper = data =>
  api.get(`/api/ui/scrapers/${data.name}/config`)

/** 获取资源仓库配置 */
export const getResourceRepo = () => api.get('/api/ui/scrapers/resource-repo')
/** 获取资源仓库的分支和标签列表 */
export const getRepoRefs = () => api.get('/api/ui/scrapers/repo-refs')
/** 保存资源仓库配置 */
export const saveResourceRepo = data => api.put('/api/ui/scrapers/resource-repo', data)
/** 获取资源包版本信息 */
export const getScraperVersions = () => api.get('/api/ui/scrapers/versions')
/** 获取弹幕源加载校验结果（哪些源因版本不满足被跳过）*/
export const getScraperLoadCheck = () => api.get('/api/ui/scrapers/load-check')
/** 加载弹幕源资源 */
export const loadScraperResources = data => api.post('/api/ui/scrapers/load-resources', data)
/** 备份弹幕源 */
export const backupScrapers = () => api.post('/api/ui/scrapers/backup')
/** 还原弹幕源 */
export const restoreScrapers = () => api.post('/api/ui/scrapers/restore')
/** 获取备份信息 */
export const getBackupInfo = () => api.get('/api/ui/scrapers/backup-info')
/** 重载弹幕源 */
export const reloadScrapers = () => api.post('/api/ui/scrapers/reload')
/** 删除弹幕源备份 */
export const deleteScraperBackup = () => api.delete('/api/ui/scrapers/backup')
/** 删除当前弹幕源 */
export const deleteCurrentScrapers = () => api.delete('/api/ui/scrapers/current')
/** 删除当前源和备份源 */
export const deleteAllScrapers = () => api.delete('/api/ui/scrapers/all')
/** 获取自动更新配置 */
export const getScraperAutoUpdate = () => api.get('/api/ui/scrapers/auto-update')
/** 保存自动更新配置 */
export const saveScraperAutoUpdate = data => api.put('/api/ui/scrapers/auto-update', data)
/** 获取全量替换配置 */
export const getScraperFullReplace = () => api.get('/api/ui/scrapers/full-replace')
/** 保存全量替换配置 */
export const saveScraperFullReplace = data => api.put('/api/ui/scrapers/full-replace', data)

/** 启动下载任务（新版后台任务模式） */
export const startScraperDownload = data => api.post('/api/ui/scrapers/download/start', data)
/** 获取下载任务状态 */
export const getScraperDownloadStatus = taskId => api.get(`/api/ui/scrapers/download/status/${taskId}`)
/** 获取当前下载任务 */
export const getCurrentScraperDownload = () => api.get('/api/ui/scrapers/download/current')
/** 取消下载任务 */
export const cancelScraperDownload = taskId => api.post(`/api/ui/scrapers/download/cancel/${taskId}`)
/** 获取GitHub Token */
export const getGithubToken = () => api.get('/api/ui/config/github-token')
/** 保存GitHub Token */
export const saveGithubToken = data => api.post('/api/ui/config/github-token', data)
/** 验证GitHub Token */
export const verifyGithubToken = data => api.post('/api/ui/config/github-token/verify', data)
/** 上传弹幕源离线包 */
export const uploadScraperPackage = (data, config) => api.post('/api/ui/scrapers/upload-package', data, config)

/** 获取元信息搜索 配置 */
export const getMetaData = () => api.get('/api/ui/metadata-sources')
/** 设置元数据 配置 */
export const setMetaData = data => api.put('/api/ui/metadata-sources', data)

/** 获取单个元数据源的配置 (新) */
export const getProviderConfig = data =>
  api.get(`/api/ui/metadata-sources/${data.providerName}/config`)

/** 设置单个元数据源的配置 (新) */
export const setProviderConfig = (providerName, data) =>
  api.put(`/api/ui/metadata-sources/${providerName}/config`, data)
/** ---------------------------------------------- 全局过滤设置 ----------------------------------------------  */
/** 获取全局过滤规则 */
export const getGlobalFilter = () => api.get('/api/ui/settings/global-filter')
/** 更新全局过滤规则 */
export const setGlobalFilter = data =>
  api.put('/api/ui/settings/global-filter', data)
/** 获取全局过滤默认规则 */
export const getGlobalFilterDefaults = () => api.get('/api/ui/settings/global-filter/defaults')

/** 获取单剧分集过滤规则 */
export const getSingleEpisodeFilter = () => api.get('/api/ui/settings/single-episode-filter')
/** 更新单剧分集过滤规则 */
export const setSingleEpisodeFilter = data =>
  api.put('/api/ui/settings/single-episode-filter', data)
/** 获取兜底全局分集标题过滤配置 */
export const getGlobalEpisodeTitleFilter = () => api.get('/api/ui/settings/global-episode-title-filter')
/** 更新兜底全局分集标题过滤配置 */
export const setGlobalEpisodeTitleFilter = data =>
  api.put('/api/ui/settings/global-episode-title-filter', data)
/** 获取兜底分集标题过滤默认正则 */
export const getGlobalEpisodeTitleFilterDefaults = () => api.get('/api/ui/settings/global-episode-title-filter/defaults')

/** 使用后端 Python regex 测试正则 */
export const testRegexPatterns = data => api.post('/api/ui/settings/regex-test', data)

/** 获取弹幕黑名单默认规则 */
export const getDanmakuBlacklistDefaults = () => api.get('/api/ui/settings/danmaku-blacklist/defaults')
/** 获取搜索源默认分集黑名单 */
export const getScraperDefaultBlacklist = (providerName) =>
  api.get(`/api/ui/scrapers/${providerName}/default-blacklist`)
/** 获取通用分集黑名单规则 */
export const getCommonBlacklist = () => api.get('/api/ui/scrapers/common-blacklist')

/** 获取bi站登录信息 */
export const getbiliUserinfo = () =>
  api.post('/api/ui/scrapers/bilibili/actions/get_login_info')
/** bilibili 登录二维码 */
export const getbiliLoginQrcode = () =>
  api.post('/api/ui/scrapers/bilibili/actions/generate_qrcode')
/** 轮训bili登录 */
export const pollBiliLogin = data =>
  api.post('/api/ui/scrapers/bilibili/actions/poll_login', data)
/** 注销bili登录 */
export const biliLogout = () =>
  api.post('/api/ui/scrapers/bilibili/actions/logout')

/** 通用 scraper action 调用 */
export const executeScraperAction = (providerName, actionName, payload = {}) =>
  api.post(`/api/ui/scrapers/${providerName}/actions/${actionName}`, payload)

/** ----------------------------------------------弹幕库----------------------------------------------  */
/** 弹幕库列表 (支持搜索和分页) */
export const getAnimeLibrary = data => api.get('/api/ui/library', data)
/** 删除单个资源 */
export const deleteAnime = data =>
  api.delete(`/api/ui/library/anime/${data.animeId}?deleteFiles=${data.deleteFiles !== false}`)
/** 获取影视信息 */
export const getAnimeDetail = data =>
  api.get(`/api/ui/library/anime/${data.animeId}/details`)

/** 保存影视信息 */
export const setAnimeDetail = data =>
  api.put(`/api/ui/library/anime/${data.animeId}`, data)

/** 创建自定义作品条目 */
export const createAnimeEntry = data => api.post('/api/ui/library/anime', data)

/** 为作品添加数据源 */
export const addSourceToAnime = data =>
  api.post(`/api/ui/library/anime/${data.animeId}/sources`, data)

/** 批量手动导入 */
export const batchManualImport = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/batch-import`, data)

/** 导入整个合集为当前源的分集（目前仅 B站 ugc_season） */
export const importCollection = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/import-collection`, {
    url: data.url,
    title: data.title,
    startEpisodeIndex: data.startEpisodeIndex,
  })

/** 校验并解析导入URL */
export const validateImportUrl = data =>
  api.post('/api/ui/validate-url', data)

/** 从URL导入弹幕 */
export const importFromUrl = data =>
  api.post('/api/ui/import-from-url', data)

/** 获取影视的资源 */
export const getAnimeSource = data =>
  api.get(`/api/ui/library/anime/${data.animeId}/sources`)

/** 检测关联冲突 */
export const checkReassociationConflicts = data =>
  api.post(`/api/ui/library/anime/${data.sourceAnimeId}/reassociate/check`, {
    targetAnimeId: data.targetAnimeId,
  })

/** 关联数据源 */
export const setAnimeSource = data =>
  api.post(`/api/ui/library/anime/${data.sourceAnimeId}/reassociate`, {
    targetAnimeId: data.targetAnimeId,
  })

/** 关联数据源并解决冲突 */
export const reassociateWithResolution = data =>
  api.post(`/api/ui/library/anime/${data.sourceAnimeId}/reassociate/resolve`, {
    targetAnimeId: data.targetAnimeId,
    resolutions: data.resolutions,
  })

/** 批量删除数据源 */
export const deleteAnimeSource = data =>
  api.post('/api/ui/library/sources/delete-bulk', { sourceIds: data.sourceIds, deleteFiles: data.deleteFiles !== false })

/** 删除单个数据源 */
export const deleteAnimeSourceSingle = data =>
  api.delete(`/api/ui/library/source/${data.sourceId}?deleteFiles=${data.deleteFiles !== false}`)

/** 数据源完结状态切换 */
export const toggleSourceFinished = data =>
  api.put(`/api/ui/library/source/${data.sourceId}/toggle-finished`)

/** 批量标记源为完结 */
export const batchSetSourceFinished = data =>
  api.post('/api/ui/library/incremental-refresh/batch-set-finished', data)

/** 批量取消源的完结标记 */
export const batchUnsetSourceFinished = data =>
  api.post('/api/ui/library/incremental-refresh/batch-unset-finished', data)

/** 数据源收藏状态 */
export const toggleSourceFavorite = data =>
  api.put(`/api/ui/library/source/${data.sourceId}/favorite`)

/** 数据源增量定时状态 */
export const toggleSourceIncremental = data =>
  api.put(`/api/ui/library/source/${data.sourceId}/toggle-incremental-refresh`)

/** 增量更新 */
export const incrementalUpdate = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/refresh?mode=incremental`)

/** 全量刷新 */
export const fullSourceUpdate = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/refresh?mode=full`)

/** 补全缺失分集 */
export const fillMissingEpisodes = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/refresh?mode=fill_missing`)

/** 获取分集 */
export const getEpisodes = data => {
  return api.get(`/api/ui/library/source/${data.sourceId}/episodes`, {
    page: data.page,
    pageSize: data.pageSize,
    danmakuLocked: data.danmakuLocked,
  })
}

/** 编辑分集信息 */
export const editEpisode = data =>
  api.put(`/api/ui/library/episode/${data.episodeId}`, data)
/** 手动导入集 */
export const manualImportEpisode = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/manual-import`, data)

/** 批量删除集 */
export const deleteAnimeEpisode = data =>
  api.post('/api/ui/library/episodes/delete-bulk', { episodeIds: data.episodeIds, deleteFiles: data.deleteFiles !== false })

/** 单集和批量共用同一个设置接口，解锁不触发刷新。 */
export const setEpisodeDanmakuLock = ({ episodeIds, locked }) =>
  api.patch('/api/ui/episodes/danmaku-lock', { episodeIds, locked })

/** 仅明确确认解锁时传入看到的锁版本，避免覆盖后来重新加的锁。 */
export const refreshEpisodeDanmaku = ({ id, unlockAndRefresh, lockVersion }) => {
  const query = unlockAndRefresh ? `?unlockAndRefresh=true&lockVersion=${encodeURIComponent(lockVersion)}` : ''
  return api.post(`/api/ui/library/episode/${id}/refresh${query}`)
}

/** 批量刷新集弹幕 */
export const refreshEpisodesBulk = data =>
  api.post('/api/ui/library/episodes/refresh-bulk', data)

/** 删除集 */
export const deleteAnimeEpisodeSingle = data =>
  api.delete(`/api/ui/library/episode/${data.id}?deleteFiles=${data.deleteFiles !== false}`)

/** 重整集数 */
export const resetEpisode = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/reorder-episodes`)

/** 拖动排序：按新顺序提交该源全部分集 ID */
export const sortEpisodes = data =>
  api.post(`/api/ui/library/source/${data.sourceId}/sort-episodes`, { episodeIds: data.episodeIds })

/** 集数偏移 */
export const offsetEpisodes = data =>
  api.post('/api/ui/library/episodes/offset', data)

/** 检测分集弹幕 XML 文件格式 */
export const detectXmlRepair = episodeIds =>
  api.post('/api/ui/library/episodes/xml-repair/detect', { episodeIds })

/** 提交批量修复分集弹幕 XML 文件任务 */
export const fixXmlRepair = episodeIds =>
  api.post('/api/ui/library/episodes/xml-repair/fix', { episodeIds })

/** 获取弹幕详情 */
export const getDanmakuDetail = data =>
  api.get(`/api/ui/comment/${data.id}`, {
    page: data.page,
    pageSize: data.pageSize,
  })

/** 刷新海报 */
export const refreshPoster = data =>
  api.post(`/api/ui/library/anime/${data.animeId}/refresh-poster`, data)

/** 精准获取资源信息 */
export const getAnimeInfoAsSource = data => {
  const detailsUrlMap = {
    bangumi: `/api/ui/metadata/bangumi/details/${data.currentId}`,
    douban: `/api/ui/metadata/douban/details/${data.currentId}`,
    tvdb: `/api/ui/metadata/tvdb/details/${data.currentId}`,
    imdb: `/api/ui/metadata/imdb/details/${data.currentId}`,
    tmdb: `/api/ui/metadata/tmdb/details/${data.mediaType}/${data.currentId}`,
  }
  const detailsUrl = detailsUrlMap[data.source]
  return api.get(detailsUrl)
}

/** ----------------------------------------------外部控制----------------------------------------------  */
/** 获取apikey */
export const getControlApiKey = () => api.get('/api/ui/config/externalApiKey')

/** 刷新apikey */
export const refreshControlApiKey = () =>
  api.post('/api/ui/config/externalApiKey/regenerate')

/** apikey 访问日志 */
export const getControlApiKeyLog = () => api.get('/api/ui/external-logs')

/** 使用当前登录身份查询单次任务，不向页面注入外部控制密钥。 */
export const getTaskDiagnostic = (action, taskId, cursor, signal) =>
  api.post('/api/ui/diagnostic', { action, arguments: { taskId, cursor } }, { signal, timeout: 5000 })

/** 识别词管理 */
export const getRecognition = () =>
  api.get('/api/ui/settings/title-recognition')

export const setRecognition = data =>
  api.put('/api/ui/settings/title-recognition', data)

export const testRecognition = data =>
  api.post('/api/ui/settings/title-recognition/test', data)

/** 获取TMDB反查配置 */
export const getTmdbReverseLookupConfig = () => api.get('/api/ui/config/tmdbReverseLookup')

/** 保存TMDB反查配置 */
export const saveTmdbReverseLookupConfig = (data) => api.post('/api/ui/config/tmdbReverseLookup', data)

/** 通用配置管理 */
export const getConfig = (key) => api.get(`/api/ui/config/${key}`)
export const setConfig = (key, value) => api.put(`/api/ui/config/${key}`, { value })
/** 获取参数配置 Schema */
export const getConfigSchema = () => api.get('/api/ui/config/schema/parameters')
/** 获取数据库和缓存连接信息 */
export const getDatabaseInfo = () => api.get('/api/ui/database-info')
export const getDefaultAIPrompts = () => api.get('/api/ui/config/ai/default-prompts')

/** AI 余额查询 */
export const getAIBalance = () => api.get('/api/ui/config/ai/balance')

/** AI 调用统计 */
export const getAIMetrics = (hours = 24, source = 'db') => api.get(`/api/ui/config/ai/metrics?hours=${hours}&source=${source}`)

/** 清空 AI 缓存 */
export const clearAICache = () => api.post('/api/ui/config/ai/cache/clear')

/** AI 连接配置与未保存参数的模型预览 */
export const saveAIConnection = data => api.put('/api/ui/config/ai/connection', data)
export const previewAIModels = data => api.post('/api/ui/config/ai/models/preview', data)

/** 获取 AI 模型列表 */
export const getAIModels = (provider, refresh = false) => api.get(`/api/ui/config/ai/models?provider=${provider}&refresh=${refresh}`)

/** AI 生成正则表达式 */
export const generateRegex = (description, existingRegex = '', context = '') =>
  api.post('/api/ui/config/ai/generate-regex', { description, existingRegex, context })

/** ---------------------------------------------- 媒体服务器 ----------------------------------------------  */
/** 获取所有媒体服务器 */
export const getMediaServers = () => api.get('/api/ui/media-servers')

/** 创建媒体服务器 */
export const createMediaServer = (data) => api.post('/api/ui/media-servers', data)

/** 更新媒体服务器 */
export const updateMediaServer = (serverId, data) => api.put(`/api/ui/media-servers/${serverId}`, data)

/** 删除媒体服务器 */
export const deleteMediaServer = (serverId) => api.delete(`/api/ui/media-servers/${serverId}`)

/** 测试媒体服务器连接 */
export const testMediaServerConnection = (serverId) => api.post(`/api/ui/media-servers/${serverId}/test`)

/** 获取媒体服务器的媒体库列表 */
export const getMediaServerLibraries = (serverId) => api.get(`/api/ui/media-servers/${serverId}/libraries`)

/** 扫描媒体服务器 */
export const scanMediaServer = (serverId, libraryIds = null) =>
  api.post(`/api/ui/media-servers/${serverId}/scan`, { library_ids: libraryIds })

/** 获取媒体项列表 */
export const getMediaItems = (params) => api.get('/api/ui/media-items', params)

/** 获取作品列表(按作品分组) */
export const getMediaWorks = (params) => api.get('/api/ui/media-works', params)

/** 获取剧集的季度信息 */
export const getShowSeasons = (title, serverId) => api.get(`/api/ui/shows/${encodeURIComponent(title)}/seasons`, { server_id: serverId })

/** 获取某一季的分集列表 */
export const getSeasonEpisodes = (title, season, serverId, page = 1, pageSize = 100) =>
  api.get(`/api/ui/shows/${encodeURIComponent(title)}/seasons/${season}/episodes`, {
    server_id: serverId,
    page,
    page_size: pageSize
  })

/** 更新媒体项 */
export const updateMediaItem = (itemId, data) => api.put(`/api/ui/media-items/${itemId}`, data)

/** 删除媒体项 */
export const deleteMediaItem = (itemId) => api.delete(`/api/ui/media-items/${itemId}`)

/** 批量删除媒体项 */
export const batchDeleteMediaItems = (payload) => api.post('/api/ui/media-items/batch-delete', payload)

/** 导入媒体项 */
export const importMediaItems = (data) => api.post('/api/ui/media-items/import', data)

/** 获取未导入媒体项数量 */
export const getUnimportedCount = (serverId, mediaType) => api.get('/api/ui/media-items/unimported-count', { server_id: serverId, media_type: mediaType })

/** 一键导入全部未导入的媒体项 */
export const importAllUnimported = (data) => api.post('/api/ui/media-items/import-all-unimported', data)

// ==================== 本地弹幕扫描 ====================
// 与后端 src/api/ui/local_danmaku.py 的 /local-danmaku/* 路由保持一致

/** 浏览本地目录（后端返回 { items, path }，这里只取 items 以兼容调用方） */
export const browseDirectory = async (fileitem, sort = 'name') => {
  const res = await api.get('/api/ui/local-danmaku/browse', { path: fileitem?.path || '/', sort })
  return { ...res, data: res.data?.items || [] }
}

/** 获取上次使用的扫描路径 */
export const getLastScanPath = () => api.get('/api/ui/local-danmaku/last-path')

/** 保存扫描路径 */
export const saveScanPath = (scanPath) => api.post('/api/ui/local-danmaku/save-path', { scanPath })

/** 扫描本地弹幕文件 */
export const scanLocalDanmaku = (scanPath) => api.post('/api/ui/local-danmaku/scan', { scanPath })

/** 创建文件夹 */
export const createFolder = (parentPath, folderName) => api.post('/api/ui/local-danmaku/folder', { parentPath, folderName })

/** 删除文件夹 */
export const deleteFolder = (folderPath) => api.delete('/api/ui/local-danmaku/folder', { params: { path: folderPath } })

/** 获取本地弹幕项列表 */
export const getLocalItems = (params) => api.get('/api/ui/local-danmaku/items', params)

/** 获取本地作品列表(按作品分组) */
export const getLocalWorks = (params) => api.get('/api/ui/local-danmaku/works', params)

/** 获取电影的弹幕文件列表 */
export const getLocalMovieFiles = (title, year = null, page = 1, pageSize = 100) =>
  api.get(`/api/ui/local-danmaku/movies/${encodeURIComponent(title)}/files`, {
    year,
    page,
    page_size: pageSize
  })

/** 获取本地剧集的季度信息 */
export const getLocalShowSeasons = (title) => api.get(`/api/ui/local-danmaku/shows/${encodeURIComponent(title)}/seasons`)

/** 获取本地某一季的分集列表 */
export const getLocalSeasonEpisodes = (title, season, page = 1, pageSize = 100) =>
  api.get(`/api/ui/local-danmaku/shows/${encodeURIComponent(title)}/seasons/${season}/episodes`, {
    page,
    page_size: pageSize
  })

/** 更新本地弹幕项 */
export const updateLocalItem = (itemId, data) => api.put(`/api/ui/local-danmaku/items/${itemId}`, data)

/** 删除本地弹幕项 */
export const deleteLocalItem = (itemId) => api.delete(`/api/ui/local-danmaku/items/${itemId}`)

/** 批量删除本地弹幕项 */
export const batchDeleteLocalItems = (itemIds) => api.post('/api/ui/local-danmaku/items/batch-delete', { itemIds })

/** 导入本地弹幕项 */
export const importLocalItems = (data) => api.post('/api/ui/local-danmaku/import', data)

// ==================== 弹幕存储批量操作 ====================

/** 预览批量迁移 */
export const previewMigrateDanmaku = (data) => api.post('/api/ui/danmaku-storage/preview-migrate', data)

/** 批量迁移弹幕文件 */
export const batchMigrateDanmaku = (data) => api.post('/api/ui/danmaku-storage/batch-migrate', data)

/** 预览批量重命名 */
export const previewRenameDanmaku = (data) => api.post('/api/ui/danmaku-storage/preview-rename', data)

/** 批量重命名弹幕文件 */
export const batchRenameDanmaku = (data) => api.post('/api/ui/danmaku-storage/batch-rename', data)

/** 预览应用模板 */
export const previewDanmakuTemplate = (data) => api.post('/api/ui/danmaku-storage/preview-template', data)

/** 应用新模板 */
export const applyDanmakuTemplate = (data) => api.post('/api/ui/danmaku-storage/apply-template', data)

/** 获取模板变量列表 */
export const getTemplateVariables = () => api.get('/api/ui/danmaku-storage/template-variables')

// --- 追更与标记管理 ---

/** 获取所有源（按番剧分组）用于批量管理，支持分页和过滤 */
export const getIncrementalRefreshSources = ({ page = 1, pageSize = 20, keyword = '', favoriteFilter = 'all', refreshFilter = 'all', typeFilter = 'all', finishedFilter = 'all', sortBy = 'created', sortOrder = 'desc' } = {}) => {
  const queryParams = new URLSearchParams({
    page: String(page),
    pageSize: String(pageSize),
    keyword,
    favoriteFilter,
    refreshFilter,
    typeFilter,
    finishedFilter,
    sortBy,
    sortOrder,
  })
  return api.get(`/api/ui/library/incremental-refresh/sources?${queryParams.toString()}`)
}

/** 获取增量追更定时任务状态 */
export const getIncrementalRefreshTaskStatus = () => api.get('/api/ui/library/incremental-refresh/task-status')

/** 批量开启/关闭追更 */
export const batchToggleIncrementalRefresh = (data) => api.post('/api/ui/library/incremental-refresh/batch-toggle', data)

/** 批量设置标记 */
export const batchSetFavorite = (data) => api.post('/api/ui/library/incremental-refresh/batch-favorite', data)

/** 批量取消标记 */
export const batchUnsetFavorite = (data) => api.post('/api/ui/library/incremental-refresh/batch-unfavorite', data)

// --- 数据库备份管理 ---

/** 获取备份列表 */
export const getBackupList = () => api.get('/api/ui/backup/list')

/** 创建备份 */
export const createBackup = () => api.post('/api/ui/backup/create')

/** 下载备份 */
export const downloadBackup = (filename) => `/api/ui/backup/download/${filename}`

/** 删除备份 */
export const deleteBackup = (filename) => api.delete(`/api/ui/backup/delete/${filename}`)

/** 批量删除备份 */
export const deleteBackupBatch = (filenames) => {
  const params = new URLSearchParams()
  filenames.forEach(f => params.append('filenames', f))
  return api.delete(`/api/ui/backup/delete-batch?${params.toString()}`)
}

/** 还原备份 */
export const restoreBackup = (data) => api.post('/api/ui/backup/restore', data)

/** 获取备份定时任务状态 */
export const getBackupJobStatus = () => api.get('/api/ui/backup/job-status')

/** 获取备份配置 */
export const getBackupConfig = () => api.get('/api/ui/backup/config')

/** 上传备份文件 */
export const uploadBackup = (file) => {
  const formData = new FormData()
  formData.append('file', file)
  return api.post('/api/ui/backup/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }
  })
}

/** ---------------------------------------------------弹幕编辑相关------------------------------------------------ */
/** 获取弹幕编辑详情（统计、分布、预览） */
export const getDanmakuEditDetail = (episodeId) => api.get(`/api/ui/danmaku/detail/${episodeId}`)

/** 分页获取弹幕列表（用于编辑预览） */
export const getDanmakuEditComments = (episodeId, params = {}) => {
  const queryParams = new URLSearchParams()
  if (params.page) queryParams.append('page', params.page)
  if (params.pageSize) queryParams.append('pageSize', params.pageSize)
  if (params.startTime !== undefined) queryParams.append('startTime', params.startTime)
  if (params.endTime !== undefined) queryParams.append('endTime', params.endTime)
  const queryString = queryParams.toString()
  return api.get(`/api/ui/danmaku/comments/${episodeId}${queryString ? `?${queryString}` : ''}`)
}

/** 应用时间偏移 */
export const applyDanmakuOffset = (data) => api.post('/api/ui/danmaku/offset', JSON.stringify(data))

/** 分集拆分 */
export const splitEpisodeDanmaku = (data) => api.post('/api/ui/danmaku/split', JSON.stringify(data))

/** 分集合并 */
export const mergeEpisodesDanmaku = (data) => api.post('/api/ui/danmaku/merge', JSON.stringify(data))

// ==================== 拆分数据源 ====================

/** 获取数据源的分集列表（用于拆分选择） */
export const getSourceEpisodesForSplit = (sourceId) =>
  api.get(`/api/ui/library/source/${sourceId}/episodes-for-split`)

/** 拆分数据源 */
export const splitSource = (animeId, data) =>
  api.post(`/api/ui/library/anime/${animeId}/split-source`, JSON.stringify(data))

/** 扫描重复条目 */
export const scanDuplicates = (strict = true) =>
  api.get(`/api/ui/library/scan-duplicates`, { strict })

/** 批量合并重复条目 */
export const batchMergeAnimes = (data) =>
  api.post('/api/ui/library/batch-merge', data)


// ========== 日历视图 ==========

/** 获取每周番表数据 */
export const getWeeklyCalendar = () => api.get('/api/ui/calendar/weekly')

/** 同步播出日程（Bangumi + Trakt） */
export const syncSchedule = () => api.post('/api/ui/calendar/sync-bangumi-schedule')

/** 清除日历同步缓存 */
export const clearCalendarCache = () => api.post('/api/ui/calendar/clear-cache')

/** 当季新番发现 */
export const discoverCurrentSeason = () => api.get('/api/ui/calendar/discover')

/** 订阅外部番（标记订阅意向，可选立即执行轮询） */
export const subscribeCalendarItem = (data) => api.post('/api/ui/calendar/subscribe', data)

/** 批量订阅外部番 */
export const batchSubscribeCalendarItems = (data) => api.post('/api/ui/calendar/subscribe/batch', data)

/** 取消订阅外部番 */
export const unsubscribeCalendarItem = (data) => api.post('/api/ui/calendar/unsubscribe', data)


// ========== 通用订阅助手 ==========

/** 探测当前可用订阅源（弹幕源 + 元数据源） */
export const getAvailableSubscriptionSources = () => api.get('/api/ui/subscriptions/available-sources')

/** 发现可订阅目标（关键词搜索 / URL 解析合集） */
// 注意：此项目的 api.get 第二个参数直接是 query params（已封装），不要再包 { params }
export const discoverSubscriptionTargets = (params) => api.get('/api/ui/subscriptions/discover', params)

// 按 URL 自动定位订阅源并发现候选（后端按各源 handled_domains 匹配，前端无需硬编码域名）
export const resolveSubscriptionUrl = (url) => api.post('/api/ui/subscriptions/resolve-url', { url })

/** 离线探索（bangumi-data 为主 + 在线为辅）：秒搜 + 多语言别名 + 平台映射 */
// onlineProvider 可选，传入则并行用在线源补充（如 bangumi / trakt）
export const discoverOfflineSubscriptionTargets = (params) => api.get('/api/ui/subscriptions/discover/offline', params)

/** 查询订阅目标 */
export const getSubscriptionTargets = (params) => api.get('/api/ui/subscriptions/targets', params)

/** 创建订阅目标（provider/type/payload 通用结构） */
export const createSubscriptionTarget = (data) => api.post('/api/ui/subscriptions/targets', data)

/** 修改订阅目标（启用状态/状态/extraData 补丁） */
export const updateSubscriptionTarget = (id, data) => api.patch(`/api/ui/subscriptions/targets/${id}`, data)

/** 取消订阅目标 */
export const deleteSubscriptionTarget = (id) => api.delete(`/api/ui/subscriptions/targets/${id}`)

/** 立即扫描订阅目标 */
export const scanSubscriptionTarget = (id) => api.post(`/api/ui/subscriptions/targets/${id}/scan`)

/** 查询订阅候选项（须传 parentId，返回含 isImported 的候选分集列表） */
export const getSubscriptionItems = (parentId) =>
  api.get('/api/ui/subscriptions/items', { parentId })

/** 移除订阅候选项（候选池无 ignored 状态，「忽略」即从池中删除） */
export const removeSubscriptionItem = (id) => api.delete(`/api/ui/subscriptions/items/${id}`)


// ========== 通知渠道 ==========

/** 获取可用渠道类型 */
export const getNotificationChannelTypes = () => api.get('/api/ui/notification/channel-types')

/** 获取指定渠道类型的配置 Schema */
export const getNotificationChannelSchema = (channelType) => api.get(`/api/ui/notification/schema/${channelType}`)

/** 获取所有通知渠道 */
export const getNotificationChannels = () => api.get('/api/ui/notification/channels')

/** 创建通知渠道 */
export const createNotificationChannel = (data) => api.post('/api/ui/notification/channels', data)

/** 更新通知渠道 */
export const updateNotificationChannel = (channelId, data) => api.put(`/api/ui/notification/channels/${channelId}`, data)

/** 删除通知渠道 */
export const deleteNotificationChannel = (channelId) => api.delete(`/api/ui/notification/channels/${channelId}`)

/** 仅查询当前渠道已声明的配置候选项。 */
export const getChannelActionCandidates = (channelId, actionKey) => api.get(`/api/ui/notification/channels/${channelId}/actions/${encodeURIComponent(actionKey)}`)

/** 测试通知渠道连接 */
export const testNotificationChannel = (channelId) => api.post(`/api/ui/notification/channels/${channelId}/test`)

/** 校验外链模式使用的自定义域名与图片静态路由 */
export const validateNotificationPublicDomain = () => api.get('/api/ui/notification/public-domain/validate')

// ========== 通知模板 ==========

/** 获取所有通知模板摘要 */
export const getNotificationTemplates = () => api.get('/api/ui/notification/templates')

/** 获取单个通知模板详情 */
export const getNotificationTemplate = (templateId) => api.get(`/api/ui/notification/templates/${templateId}`)

/** 更新通知模板 */
export const updateNotificationTemplate = (templateId, data) => api.put(`/api/ui/notification/templates/${templateId}`, data)

/** 预览通知模板 */
export const previewNotificationTemplate = (data) => api.post('/api/ui/notification/templates/preview', data)


// ========== 海报搜索 ==========

/** 查找作品的本地海报路径 */
export const getLocalImage = (params) => api.get('/api/ui/poster/local-image', params)

/** 下载网络海报到本地缓存 */
export const downloadPosterToLocal = (data) => api.post('/api/ui/poster/download-to-local', data)

/** 从 Fanart.tv 搜索海报 */
export const searchFanartPosters = (params) => api.get('/api/ui/poster/fanart', params)

// ========== 弹幕库分组 ==========

/** 获取所有分组 */
export const getAnimeGroups = () => api.get('/api/ui/anime/groups')

/** 创建分组 */
export const createAnimeGroup = (data) => api.post('/api/ui/anime/groups', data)

/** 重命名分组 */
export const renameAnimeGroup = (groupId, data) => api.patch(`/api/ui/anime/groups/${groupId}`, data)

/** 删除分组（关联条目自动脱离分组） */
export const deleteAnimeGroup = (groupId) => api.delete(`/api/ui/anime/groups/${groupId}`)

/** 批量更新分组排序 */
export const reorderAnimeGroups = (data) => api.patch('/api/ui/anime/groups/reorder', data)

/** 设置或清除条目所属分组（groupId=null 则移出分组） */
export const setAnimeGroupMembership = (animeId, data) => api.patch(`/api/ui/anime/${animeId}/group`, data)


/** ---------------------------------------------------缓存管理相关开始------------------------------------------------ */
/** 获取缓存统计信息 */
export const getCacheStats = () => api.get('/api/ui/cache/stats')

/** 获取缓存条目列表 */
export const getCacheList = (params) => api.get('/api/ui/cache/list', params)

/** 清除缓存 */
export const clearCache = (region) => api.delete('/api/ui/cache/clear', { params: { region } })

/** 删除单条缓存 */
export const deleteCacheKey = (key, region) => api.delete('/api/ui/cache/key', { params: { key, region } })
/** ---------------------------------------------------缓存管理相关结束------------------------------------------------ */

/** 获取单条缓存完整值 */
export const getCacheDetail = (key, region) => api.get('/api/ui/cache/detail', { key, region })

/** 获取备份详情 */
export const getBackupDetail = (filename) => api.get(`/api/ui/backup/detail/${filename}`)

/** 备份预检 */
export const backupDryRun = (data) => api.post('/api/ui/backup/dry-run', data)

/** 匹配调试 */
export const matchTrace = (data) => api.post('/api/ui/debug/match-trace', data)

// ==================== 系统健康度 ====================
export const getScraperHealthStats = () => api.get('/api/ui/system-health/scraper-stats')
export const resetScraperHealthStats = () => api.post('/api/ui/system-health/scraper-stats/reset')
export const getSystemHealthSummary = () => api.get('/api/ui/system-health/summary')
export const getSetupStatus = () => api.get('/api/ui/system-health/setup')
export const getDashboardOverview = () => api.get('/api/ui/dashboard/overview')
export const getConfigScore = () => api.get('/api/ui/system-health/config-score')
export const getAnimePriority = () => api.get('/api/ui/system-health/anime-priority')
export const setAnimePriority = (data) => api.post('/api/ui/system-health/anime-priority', data)
export const batchSetAnimePriority = (data) => api.post('/api/ui/system-health/anime-priority/batch', data)

// ==================== 诊断中心 ====================
export const getEnvironmentInfo = () => api.get('/api/ui/diagnostics/environment')
export const analyzeLogDiagnostics = (hours = 24) => api.get(`/api/ui/diagnostics/log-analysis?hours=${hours}`)
export const getFullDiagnostics = () => api.get('/api/ui/diagnostics/full')

// ==================== 数据体检 ====================
export const scanDataIssues = (limit = 50) => api.get(`/api/ui/data-check/scan?limit=${limit}`)
export const fixOrphanEpisodes = () => api.post('/api/ui/data-check/fix-orphans')
export const clearBrokenMappings = () => api.post('/api/ui/data-check/clear-mapping')

// ==================== 识别词检测 ====================
export const checkRecognitionConflicts = () => api.get('/api/ui/recognition-check/conflicts')
export const testRecognitionRule = (data) => api.post('/api/ui/recognition-check/test', data)

// ==================== 配置变更历史 ====================
export const getConfigHistory = (params) => api.get('/api/ui/config-history/list', params)
export const rollbackConfig = (data) => api.post('/api/ui/config-history/rollback', data)
export const clearConfigHistory = () => api.post('/api/ui/config-history/clear')

// ==================== 任务画像 / 容量趋势 ====================
export const getTaskProfiles = (days = 7) => api.get(`/api/ui/task-profile/summary?days=${days}`)
export const getTaskTimeline = (taskId) => api.get('/api/ui/task-profile/timeline', { task_id: taskId })
export const getCapacityTrends = () => api.get('/api/ui/trends/capacity')
export const getCurrentCapacity = () => api.get('/api/ui/trends/current')

// ==================== 性能统计 ====================
export const getPerfStats = (days = 7) => api.get(`/api/ui/perf/stats?days=${days}`)
// 系统资源监控（system_metrics）：最新分组指标 + 未解决告警
export const getSystemMetrics = () => api.get('/api/ui/perf/system-metrics')
// 单个系统指标的历史趋势（画折线用）
export const getSystemMetricHistory = (category, metric, hours = 24) =>
  api.get(`/api/ui/perf/system-metrics/history?category=${encodeURIComponent(category)}&metric=${encodeURIComponent(metric)}&hours=${hours}`)

// ==================== 安全审计 ====================
export const getAuditLogs = (params) => api.get('/api/ui/audit/logs', params)
export const getSessionStats = () => api.get('/api/ui/audit/session-stats')
export const clearAuditLogs = () => api.post('/api/ui/audit/clear')

// ==================== 日程增强 ====================
export const getUpcomingShows = (days = 7) => api.get(`/api/ui/calendar/upcoming?days=${days}`)
export const getStaleEpisodes = () => api.get('/api/ui/calendar/stale-episodes')

// ==================== AI 可解释性 ====================
export const getRecentAIMatches = (limit = 20) => api.get(`/api/ui/ai-explain/recent-matches?limit=${limit}`)
export const getAIMatchExplainStats = (hours = 24) => api.get(`/api/ui/ai-explain/stats?hours=${hours}`)
export const getLowConfidenceMatches = () => api.get('/api/ui/ai-explain/low-confidence')

// ==================== 本地扫描增量 ====================
export const getScanIndexStats = () => api.get('/api/ui/local-scan/index-stats')
export const rebuildScanIndex = () => api.post('/api/ui/local-scan/rebuild-index')
export const getScanIndexDetail = (params) => api.get('/api/ui/local-scan/index-detail', params)

// ==================== 媒体服务器条目反查与绑定 ====================
/** 在指定媒体服务器中按关键词反查候选条目 */
export const lookupMediaServerItems = (serverId, data) =>
  api.post(`/api/ui/media-server/${serverId}/lookup`, data)

/** 将反查选中的条目绑定到作品 */
export const bindMediaServerToAnime = (animeId, data) =>
  api.put(`/api/ui/library/anime/${animeId}/bind-media-server`, data)
