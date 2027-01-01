"""
默认配置定义
每个配置项格式: (默认值, 描述)

注意: 某些配置需要在运行时动态生成(如jwtSecretKey),这些配置在main.py中单独处理
"""

from src.schemas.media_types import (
    STORAGE_TEMPLATE_VARIABLES_DESC,
    STORAGE_TYPES,
    get_type_label,
    storage_config_keys,
)


def get_default_configs(settings=None, ai_prompts=None):
    """
    获取默认配置字典

    Args:
        settings: FastAPI settings对象,用于获取JWT过期时间等配置
        ai_prompts: AI提示词字典,包含DEFAULT_AI_MATCH_PROMPT等

    Returns:
        dict: 默认配置字典
    """
    configs = {
        # 缓存 TTL
        'searchTtlSeconds': (10800, '搜索结果的缓存时间（秒），最低3小时。'),
        'episodesTtlSeconds': (10800, '分集列表的缓存时间（秒），最低3小时。'),
        'baseInfoTtlSeconds': (10800, '基础媒体信息（如爱奇艺）的缓存时间（秒），最低3小时。'),
        'metadataSearchTtlSeconds': (10800, '元数据（如TMDB, Bangumi）搜索结果的缓存时间（秒），最低3小时。'),

        # API 和 Webhook
        # why: 前端通过 PUT /api/ui/config/custom_api_domain（下划线）保存；
        # 后端所有读取统一使用 get_validated_public_domain(config_service) 工具函数，
        # 不再直接读此 key，保持全链路一致。
        'custom_api_domain': ('', '用于拼接弹幕API地址的自定义域名（必须是 https:// 开头的公网地址）。'),
        'webhookApiKey': ('', '用于Webhook调用的安全密钥。'),
        'trustedProxies': ('', '受信任的反向代理IP列表，用逗号分隔。当请求来自这些IP时，将从 X-Forwarded-For 或 X-Real-IP 头中解析真实客户端IP。'),
        'webhookEnabled': ('true', '是否全局启用 Webhook 功能。'),
        'webhookDelayedImportEnabled': ('false', '是否为 Webhook 触发的导入启用延时。'),
        'webhookDelayedImportHours': ('24', 'Webhook 延时导入的小时数。'),
        'webhookFilterMode': ('blacklist', 'Webhook 标题过滤模式 (blacklist/whitelist)。'),
        'webhookFilterRegex': ('', '用于过滤 Webhook 标题的正则表达式。'),
        'webhookLogRawRequest': ('false', '是否记录 Webhook 的原始请求体。'),
        'webhookDeleteSyncEnabled': ('false', '是否启用 Webhook 删除同步。启用后，媒体库中删除媒体时同步删除本地对应的弹幕数据。'),
        'externalApiKey': ('', '用于外部API调用的安全密钥。'),
        'externalApiDuplicateTaskThresholdHours': (3, '（外部API）重复任务提交阈值（小时）。在此时长内，不允许为同一媒体提交重复的自动导入任务。0为禁用。'),
        'webhookCustomDomain': ('', '用于拼接Webhook URL的自定义域名。'),

        'danmakuTimingRules': ('[]', '类 DandanPlay 接口输出校时规则，仅影响播放响应，不改库内时间轴。'),

        # Telegram 搜索体验
        'telegramSearchPosterCollage': ('true', 'Telegram 搜索结果是否将各条目海报聚合为一张带序号的九宫格图先发出。'),

        # 通知消息汇总（智能洪峰检测）
        'notificationSurgeAggregationEnabled': ('true', '是否启用通知消息智能汇总。启用后，当短时间内产生大量同类通知（如批量导入）时，自动合并为一条汇总消息，避免消息轰炸。仅对成功类通知生效，失败类通知始终逐条发送。'),
        'notificationSurgeWindowSeconds': ('30', '通知汇总的时间窗口（秒）。在此窗口内统计同类通知数量并合并发送。'),
        'notificationSurgeThreshold': ('5', '通知汇总触发阈值。当同类成功通知在时间窗口内达到此数量后，后续同类通知转入汇总合并发送。'),

        # 登录安全
        'loginMaxFailCount': (3, '登录失败次数上限。同一 IP 在达到此次数后将被临时锁定。0为禁用暴力破解防护。'),
        'loginLockoutMinutes': (60, '登录锁定时长（分钟）。超过失败上限后，该 IP 需等待此时长才能重试。'),

        # 代理
        'proxyMode': ('none', '代理模式: none(不使用代理), http_socks(HTTP/SOCKS代理), accelerate(加速代理)'),
        'proxyUrl': ('', '全局HTTP/HTTPS/SOCKS5代理地址。'),
        'proxyEnabled': ('false', '是否全局启用代理。'),  # 保留兼容性
        'proxySslVerify': ('true', '使用HTTPS代理时是否验证SSL证书。设为false可解决自签名证书问题。'),
        'accelerateProxyUrl': ('', '加速代理地址，如 https://your-proxy.vercel.app'),

        # 元数据源
        'tmdbApiKey': ('', '用于访问 The Movie Database API 的密钥。'),
        'tmdbApiBaseUrl': ('https://api.themoviedb.org', 'TMDB API 的基础域名。'),
        'tmdbImageBaseUrl': ('https://image.tmdb.org', 'TMDB 图片服务的基础 URL。'),
        'tvdbApiKey': ('', '用于访问 TheTVDB API 的密钥。'),
        'bangumiClientId': ('', 'Bangumi OAuth App ID。'),
        'bangumiClientSecret': ('', 'Bangumi OAuth App Secret。'),
        'bangumiRedirectUri': ('', 'Bangumi 应用登记的完整回调地址，留空时由浏览器生成。'),
        # why: 以下两项此前仅在 metadata_sources/bangumi.py 的 config_keys 中声明，
        # 未在此注册，导致缺少默认值与描述，现补齐。
        'bangumiApiBaseUrl': ('https://api.bgm.tv', 'Bangumi API 的基础域名，可改为镜像地址。'),
        'bangumiImageBaseUrl': ('https://lain.bgm.tv', 'Bangumi 图片服务的基础域名，可改为镜像地址。'),
        'bangumiDataSyncEnabled': ('false', '是否启用 bangumi-data 离线索引定时同步。'),
        'bangumiDataOfflineEnabled': ('true', '是否启用 bangumi-data 离线库辅助（开=离线库+API补充，关=仅用API）。'),
        'bangumiDataSyncCron': ('0 4 * * *', 'bangumi-data 离线索引同步的 cron 表达式（默认每天 4:00）。'),
        'bangumiDataUrl': ('https://unpkg.com/bangumi-data@0.3/dist/data.json', 'bangumi-data 数据集的下载地址（CDN）。支持自定义镜像，多个地址用英文逗号分隔，按顺序回退。'),
        'bangumiDataLocalLoadRecord': ('', '本地打包 data.json 的加载记录（JSON：含文件哈希/条数/时间），启动时比对哈希决定是否重新加载，请勿手动修改。'),
        'doubanCookie': ('', '用于访问豆瓣API的Cookie。'),
        'imdbUseApi': ('true', 'IMDb 是否优先使用第三方 API（api.tiffara.com），关闭则优先使用官网。'),
        'imdbEnableFallback': ('true', 'IMDb是否启用兜底机制。当主方式失败时,自动尝试另一种方式。'),

        # 诊断仅采集进程内数值摘要，不记录请求或弹幕正文。
        'diagnosticsEnabled': ('true', '启用诊断摘要采集，重启生效。'),
        'mcpEnabled': ('true', '允许使用外部密钥访问只读 MCP 工具。'),
        'assistantDomainToolsEnabled': ('true', '允许站内助手使用只读领域工具，重启生效。'),
        'diagnosticsSampleRate': ('0.05', '成功任务采样比例（0 到 1），重启生效。'),

        # 弹幕源
        'rustAccelerationEnabled': ('false', '启用可选 Rust 弹幕加速，不支持的输入使用 Python。'),
        'rustDisabledOperations': ('["fallback_match_scores"]', '禁用的 Rust 操作名；独立评分尚无稳定收益，默认使用 Python。'),
        'danmakuOutputLimitPerSource': ('-1', '弹幕输出上限。-1为无限制。超出限制时按时间段均匀采样。'),
        'danmakuMergeOutputEnabled': ('false', '是否启用合并输出。启用后，将所有源的弹幕合并后再进行均衡采样输出。'),
        'danmakuChConvert': ('0', '弹幕简繁转换。0-不转换，1-转换为简体，2-转换为繁体。'),
        'danmakuChConvertPriority': ('player', '简繁转换优先级。player-播放器优先（播放器明确指定时覆盖服务端配置），server-服务端优先（始终使用服务端配置）。'),
        'danmakuTopConvertTo': ('none', '顶部弹幕(mode=5)转换目标。none-不转换，bottom-转为底部，scroll-转为滚动。仅在输出时转换，基于原始类型一次性映射，不影响已存储的弹幕。'),
        'danmakuBottomConvertTo': ('none', '底部弹幕(mode=4)转换目标。none-不转换，top-转为顶部，scroll-转为滚动。仅在输出时转换，基于原始类型一次性映射，不影响已存储的弹幕。'),
        'danmakuLikesFetchEnabled': ('true', '是否在下载弹幕时获取并存储点赞信息。关闭后新下载的弹幕不会包含点赞数据。'),
        'danmakuLikesOutputEnabled': ('true', '是否在弹幕输出中显示点赞状态。关闭后即使弹幕文件中包含点赞信息也不会输出。'),
        'danmakuLikesStyle': ('heart_white', '点赞显示样式。可选：heart_white(🤍/🔥)、heart_red(❤️/🔥)、heart_outline(♡/🔥)、like_bracket([👍]/[🔥])、text(点赞/热门)、num_only(+数字)。danmakuLikesOutputEnabled=false 时此配置无效。'),
        'danmakuRandomColorMode': ('off', '弹幕颜色转换模式：off(不使用)、white_to_random(白色弹幕随机染色)、all_random(全部随机染色)、all_white(全部变白色)。'),
        'danmakuRandomColorPalette': (
            '16777215,16777215,16777215,16777215,16777215,16777215,16777215,16777215,16744319,16752762,16774799,9498256,8388564,8900346,14204888,16758465',
            '弹幕随机颜色色板，逗号分隔的十进制颜色值，默认加大白色概率。'
        ),
        'danmakuBlacklistEnabled': ('false', '是否启用弹幕黑名单过滤。启用后，将过滤掉匹配黑名单正则表达式的弹幕。'),
        'danmakuBlacklistPatterns': (r'2333|666|哈哈哈|牛逼|前排|抢前排|第[0-9一二三四五六七八九十百千]+排|空降|到此一游|打卡|报道|报到|学[jJvVaA]+|后台播放|生日快乐|现在.+点|几点了|^\d+小时|^\d+分钟|^\d+秒|^\d{4}年|^\d+月\d+日|纯享版|三连|一键三连|恰饭|币没了|热乎的|^\d+分钟前|白嫖|奥利给|寄了|蚌埠住了|蚌住|绷不住|笑死|草|泪目|哭了|泪奔|我哭了|弹幕护体|高考加油|上岸|保佑|还愿|活该|大快人心|报应|吓得我|一个巴掌拍不响|苍蝇不叮无缝的蛋|可怜之人必有可恨之处|^从.{0,8}来的|广东人|四川人|东北人|山东人|河南人|江苏人|浙江人|上海人|北京人|我老婆|我老公|我儿子|我女儿|我妈|爸|弟|姐|szd|真香|真恶心|太丑了|太美了|抱走|承包|舔屏|鼻血|已存|壁纸|手机壁纸|桌面|高清|无码|开车|手动狗头|手动滑稽|doge|妙啊|寄寄+|111+|222+|333+|444+|555+|777+|888+|999+|000+|(.)\1{6,}|^.{0,9}\(|^[\u4e00-\u9fa5\w]{0,10} \)|^[^\u4e00-\u9fa5]{8,}\(|[·・]?(■|▂|▃|▄|▅|▆|▇|█){3,}[·・]?|^[\u4e00-\u9fa5]{5}[，,][\u4e00-\u9fa5]{7}[，,][\u4e00-\u9fa5]{5} \)|见.{0,6}滚|滚.{0,6}见|智障|弱智|脑残|垃圾|辣鸡|恶心|死全家|去死妈|死爹|去死|傻逼|傻B|SB|sb|S ?b|cnm|你妈|NMSL|nm+l|tmd|他妈|操|艹|曹|叉|尼玛|泥马|日你|日死|去死吧|傻吊|阳痿|早泄|卖鲍|约炮|赌博|菠菜|开盘|杀猪盘|三狗|pg|AG|DG|OB|MG|BBIN|PT|EA|JDB|已三连|已投币|已充电|已关注|已收藏|已点赞|已打赏|已上舰|已续舰|提督|总督|舰长|大会员|年度大会员|小心心|辣条|打call|冲鸭|yyds|YYDS|绝绝子|神作|神番|封神|名场面|修罗场|真香警告|社死|翻车|贴贴|抱抱|亲亲|我爱你|娶我|嫁我|已婚|已离婚|已出轨|已出柜|已弯|已直|已黑化|已净化|已成佛|已飞升|已圆寂|已投胎|已退网|已退圈|已取关|已拉黑|已举报|已切割|已脱粉|已回踩|已反黑|已洗白|世界尽头|冷酷异变|生崽|生猴子|生一窝|小奶猫|小奶狗|小奶狐|小奶狼|小奶龙|舔狗|舔狼|上头了|太上头|眼睛怀孕|耳朵怀孕|妊娠纹|打桩机|大力出奇迹|黑化强三倍|洗白弱三倍|寄中寄|寄里寄气|玉玉了|已紫砂|我裂开了|xswl|awsl|AWSL|好甜|好刀|锁死|嗑疯了|嗑到脑溢血|嗑拉了|嗑吐了|cp粉狂喜|大型发糖|大型撒狗粮|大型虐狗|大型修罗场|大型翻车现场|大型社死现场|大型真香现场|大型纪录片|太顶了|太硬了|太粗了|太长了|太快了|太刺激了|爽飞了|高潮了|喷了|射了|已升天|手动@所有人|我来晚了|我先润了|我先溜了|我先寄了|88|886|拜拜|202[5-9]|2030|新年快乐|跨年快乐|龙年大吉|恭喜发财|暴富|脱单', '弹幕黑名单正则表达式，使用 | 分隔多个规则。匹配弹幕内容(m字段)，不区分大小写。'),
        'scraperVerificationEnabled': ('false', '是否启用搜索源签名验证。'),
        'globalEpisodeTitleFilterEnabled': ('false', '是否启用兜底全局分集标题过滤。启用后，在所有分集获取路径（搜索预览、导入、预下载、自动导入、Webhook等）统一按全局正则过滤分集标题。'),
        'globalEpisodeTitleFilterRegex': ('', '兜底全局分集标题过滤正则。匹配到的分集标题将被过滤（不区分大小写）。可在设置页点击“填充默认规则”写入内置默认正则。globalEpisodeTitleFilterEnabled=false 时此配置无效。'),
        'bilibiliCookie': ('', '用于访问B站API的Cookie，特别是buvid3。'),
        'gamerCookie': ('', '用于访问巴哈姆特动画疯的Cookie。'),
        'matchFallbackEnabled': ('false', '是否为匹配接口启用后备机制（自动搜索导入）。'),
        'matchFallbackBlacklist': ('', '匹配后备黑名单，使用正则表达式过滤文件名，匹配的文件不会触发后备机制。'),
        'matchFallbackTimeout': ('60', '后备匹配接口(/match)等待结果的最大秒数。-1 表示无限等待直到匹配完成；超时后返回未匹配，匹配任务继续在后台运行。'),
        'searchFallbackEnabled': ('false', '是否为搜索接口启用后备搜索功能（全网搜索）。'),
        'searchFallbackTimeout': ('60', '后备搜索接口等待结果的最大秒数，默认60秒。-1 表示无限等待；超时返回空结果，搜索任务继续在后台运行。'),
        'parallelSearchEnabled': ('false', '是否启用并行搜索。启用后备搜索时并发请求各搜索源，速度更快但对源站压力更大。需启用匹配后备或后备搜索。'),
        'fallbackSearchPosterCollage': ('true', '后备搜索完成通知是否将各结果海报聚合为一张带序号的九宫格图一并推送（仅支持图片的渠道生效，失败自动降级纯文字，异步执行不阻塞搜索返回）。'),

        # 弹幕文件路径配置
        'customDanmakuPathEnabled': ('false', '是否启用自定义弹幕文件保存路径。'),
        # 电影/电视节目/OVA/综艺/短剧 的目录与模板统一由 src.schemas.media_types.STORAGE_TYPES 派生（见文件末尾）

        'iqiyiUseProtobuf': ('false', '（爱奇艺）是否使用新的Protobuf弹幕接口（实验性）。'),
        'gamerUserAgent': ('', '用于访问巴哈姆特动画疯的User-Agent。'),

        # 搜索性能优化
        'searchMaxResultsPerSource': ('30', '每个搜索源最多返回的结果数量。设置较小的值可以提高搜索速度。'),

        # 搜索结果信息增强（通用架构：补全缺失的年份、集数等字段）
        'searchEnrichResults': ('false', '是否在搜索阶段自动补全缺失信息（年份、集数等）。开启后搜索速度变慢但信息更完整。'),
        'searchEnrichLimit': ('10', '信息增强时最多处理前 N 条结果。设置较小的值可避免请求过多拖慢搜索。'),
        'searchEnrichTimeout': ('5', '单个源信息增强的超时时间（秒）。超时后保持原值（可能为空）。'),
        'searchEnrichFields': ('year,episodeCount', '需要补全的字段列表（逗号分隔）。当前支持：year, episodeCount。'),

        # 全局过滤（搜索结果标题）
        'search_result_global_blacklist_cn': (r'特典|预告|广告|菜单|花絮|特辑|速看|资讯|彩蛋|直拍|直播回顾|片头|片尾|幕后|映像|番外篇|纪录片|访谈|番外|短片|加更|走心|解忧|纯享|解读|揭秘|赏析', '用于过滤搜索结果标题的全局中文黑名单(正则表达式)。'),
        'search_result_global_blacklist_eng': (r'NC|OP|ED|SP|OVA|OAD|CM|PV|MV|BDMenu|Menu|Bonus|Recap|Teaser|Trailer|Preview|CD|Disc|Scan|Sample|Logo|Info|EDPV|SongSpot|BDSpot', '用于过滤搜索结果标题的全局英文黑名单(正则表达式)。'),

        'mysqlBinlogRetentionDays': (3, '（仅MySQL）自动清理多少天前的二进制日志（binlog）。0为不清理。需要SUPER或BINLOG_ADMIN权限。'),

        # 顺延机制配置
        'webhookFallbackEnabled': ('false', '是否启用Webhook顺延机制。当选中的源没有有效分集时，自动尝试下一个源。'),
        'externalApiFallbackEnabled': ('false', '是否启用外部控制API/匹配后备/后备搜索顺延机制。当选中的源没有有效分集时，自动尝试下一个源。'),

        # 增量追更配置
        'incrementalRefreshMaxFailures': (10, '增量追更最大失败次数。超过此次数后自动禁用该源的追更功能。'),

        # 预下载配置
        'preDownloadNextEpisodeEnabled': ('false', '是否启用预下载下一集弹幕。当播放当前集时，自动下载下一集的弹幕。需要启用匹配后备或后备搜索。'),

        # 弹幕自动刷新配置
        'danmakuAutoRefreshDays': ('0', '弹幕自动刷新间隔天数。当请求弹幕时，若弹幕获取时间超过此天数则自动触发刷新。设为 0 禁用此功能。'),
        # 弹幕自动刷新条数阈值。仅当某集弹幕条数低于此值时才触发自动刷新，避免对已抓全的弹幕重复刷新。
        'danmakuRefreshThreshold': ('5000', '弹幕自动刷新条数阈值。当触发自动刷新检测时，仅当该集现有弹幕条数低于此值才会重新抓取。设为 0 表示不限制条数（始终按天数刷新）。'),

        # 季度映射配置
        'homeSearchEnableTmdbSeasonMapping': ('false', '是否启用主页搜索 TMDB季度映射。启用后，系统会通过TMDB等元数据源获取季度名称，提高多季度剧集的匹配准确率。'),
        'fallbackSearchEnableTmdbSeasonMapping': ('false', '是否启用后备搜索 TMDB季度映射。启用后，系统会通过TMDB等元数据源获取季度名称，提高多季度剧集的匹配准确率。'),
        'webhookEnableTmdbSeasonMapping': ('false', '是否启用Webhook TMDB季度映射。启用后，系统会通过TMDB等元数据源获取季度名称，提高多季度剧集的匹配准确率。'),
        'matchFallbackEnableTmdbSeasonMapping': ('false', '是否启用匹配后备 TMDB季度映射。启用后，系统会通过TMDB等元数据源获取季度名称，提高多季度剧集的匹配准确率。'),
        'externalSearchEnableTmdbSeasonMapping': ('false', '是否启用外部控制-搜索媒体 TMDB季度映射。启用后，系统会通过TMDB等元数据源获取季度名称，提高多季度剧集的匹配准确率。'),
        'autoImportEnableTmdbSeasonMapping': ('false', '是否启用全自动导入 TMDB季度映射。启用后，系统会通过TMDB等元数据源获取季度名称，提高多季度剧集的匹配准确率。'),
        'seasonMappingMetadataSource': ('tmdb', 'TMDB季度映射使用的元数据源。可选值: tmdb, tvdb, imdb, douban, bangumi。'),

        # 媒体服务器配置
        'mediaServerAutoImport': ('false', '是否自动导入新扫描到的媒体项'),
        'mediaServerSyncInterval': ('3600', '媒体服务器同步间隔(秒)'),

        # Docker 容器管理配置
        'containerName': ('misaka_danmu_server', '当前运行的 Docker 容器名称，用于重启和更新操作。'),
        'dockerImageName': ('l429609201/misaka_danmu_server:latest', 'Docker 镜像名称（含标签），用于一键更新功能。'),

        # 二次元壁纸配置
        # why：初次使用时写入默认地址，用户可在设置页替换为其他随机图源；
        # 留空时壁纸主题仅显示本地渐变兜底，不向外部发起请求。
        'wallpaperAcgUrl': ('https://www.loliapi.com/acg/pc/', '二次元壁纸图源地址。「二次元壁纸」页面样式的背景图将从此地址获取。留空则仅显示渐变兜底。'),
    }

    # 按类型的弹幕存储配置（STORAGE_TYPES 唯一数据源）：
    # 基础类型（电影/电视节目）带默认值；带回退的类型默认留空 = 沿用回退类型，保证升级后已有路径不变
    for media_type, spec in STORAGE_TYPES.items():
        label = get_type_label(media_type)
        dir_key, template_key = storage_config_keys(spec.prefix)
        if spec.fallback:
            fallback_label = get_type_label(spec.fallback)
            dir_desc = f'{label}弹幕文件存储的根目录；留空则使用{fallback_label}目录。'
            template_desc = f'{label}弹幕文件命名模板，变量同{fallback_label}模板；留空则使用{fallback_label}模板。'
        else:
            dir_desc = f'{label}弹幕文件存储的根目录。'
            template_desc = f'{label}弹幕文件命名模板。{STORAGE_TEMPLATE_VARIABLES_DESC}'
        configs[dir_key] = (spec.default_dir, dir_desc)
        configs[template_key] = (spec.default_template, template_desc)

    # 添加需要settings的配置
    if settings:
        configs['jwtExpireMinutes'] = (settings.jwt.access_token_expire_minutes, 'JWT令牌的有效期（分钟），范围 1～43200（最长30天）。')

    # 添加AI相关配置
    if ai_prompts:
        configs.update({
            # 御坂助手（弹幕库助手 LLM 对话 + 任务气泡播报）
            'assistantEnabled': ('false', '御坂助手总开关(默认关)：关闭后网页端不显示助手入口与面板，也不轮询任务播报。'),
            'assistantPetVisible': ('true', '启用助手后默认展示动态形象；关闭时只显示简洁圆形按钮。'),
            'assistantPetDefault': ('builtin', '助手全局默认形象，builtin 使用内置动态御坂。'),
            'assistantChannelChatEnabled': ('true', '是否允许通知渠道(Telegram/企业微信等)与御坂助手自然语言对话。'),
            'assistantChannelUsername': ('admin', '渠道御坂助手复用的 Web 用户名（单用户部署）。'),
            'assistantNotifyEnabled': ('true', '是否启用御坂助手任务气泡播报(网页端看板娘主动提示任务动态)。'),
            'assistantNotifyOnComplete': ('true', '御坂播报：任务完成时提示。'),
            'assistantNotifyOnFailed': ('true', '御坂播报：任务失败时提示。'),
            'assistantNotifyOnStart': ('false', '御坂播报：新任务开始时提示(默认关，避免频繁打扰)。'),
            'assistantNotifyInterval': ('15', '御坂任务播报的轮询间隔(秒)，范围 10-60。'),
            # 御坂助手高级 LLM 参数（参考 MoviePilot AI Agent）
            'assistantTemperature': ('0.7', 'LLM 温度 0-2，控制回答随机性。0=精确，0.7=平衡，2=创意。'),
            'assistantMaxTokens': ('2000', 'LLM 最大输出 token 数，范围 100-8000。'),
            'assistantTopP': ('0.9', 'Top-p 采样 0-1，控制词汇多样性。'),
            'assistantPresencePenalty': ('0.0', '存在惩罚 -2到2，抑制重复话题。'),
            'assistantFrequencyPenalty': ('0.0', '频率惩罚 -2到2，抑制重复用词。'),
            'assistantTimeout': ('120', 'API 请求超时秒数（10-300）。慢速模型（o3/o4）建议 180-300。'),
            'assistantProxyEnabled': ('false', '是否为御坂助手启用代理（复用全局 proxyUrl 配置）。'),
            'aiMatchEnabled': ('false', '是否启用AI智能匹配。启用后，在自动匹配场景(外部API、Webhook、匹配后备)中使用AI选择最佳搜索结果。'),
            'aiFallbackEnabled': ('true', '是否启用传统匹配兜底。当AI匹配失败时，自动降级到传统匹配算法。'),
            'aiProvider': ('deepseek', 'AI提供商: deepseek, siliconflow, openai, gemini'),
            'aiApiKey': ('', 'AI服务的API密钥'),
            'aiBaseUrl': ('', 'AI服务的Base URL (可选,用于自定义接口)'),
            'aiModel': ('', 'AI模型名称，通过提供商接口刷新获取，如: deepseek-chat, gpt-4o, gemini-2.5-flash'),
            'aiPrompt': (ai_prompts.get('DEFAULT_AI_MATCH_PROMPT', ''), 'AI智能匹配提示词'),
            'aiRecognitionEnabled': ('false', '是否启用AI辅助识别。启用后，在自动刮削任务中使用AI识别标题和季度信息。'),
            'aiRecognitionPrompt': (ai_prompts.get('DEFAULT_AI_RECOGNITION_PROMPT', ''), 'AI辅助识别提示词'),
            'aiAliasCorrectionEnabled': ('false', '是否启用AI别名修正。启用后，在自动刮削任务中使用AI验证和修正别名。'),
            'aiAliasValidationPrompt': (ai_prompts.get('DEFAULT_AI_ALIAS_VALIDATION_PROMPT', ''), 'AI别名验证提示词'),
            'aiAliasExpansionEnabled': ('false', '是否启用AI别名扩展。启用后，当元数据源返回非中文标题时，使用AI生成可能的别名用于搜索。'),
            'aiAliasExpansionPrompt': (ai_prompts.get('DEFAULT_AI_ALIAS_EXPANSION_PROMPT', ''), 'AI别名扩展提示词'),
            'aiNameConversionEnabled': ('false', '是否启用AI名称转换（兜底）。启用后，当元数据源查询失败时使用AI进行名称转换。'),
            'aiNameConversionPrompt': (ai_prompts.get('DEFAULT_AI_NAME_CONVERSION_PROMPT', ''), 'AI名称转换提示词'),
            'aiLogRawResponse': ('false', '是否记录AI原始响应到日志文件'),
            'aiThinkingEnabled': ('false', '是否启用DeepSeek思考模式。启用后，AI在输出最终答案前会先进行思维链推理，可提升准确性但会增加耗时和token消耗。仅对DeepSeek提供商生效。'),
            'seasonMappingPrompt': (ai_prompts.get('DEFAULT_AI_SEASON_MAPPING_PROMPT', ''), 'AI季度映射提示词。用于指导AI从元数据源搜索结果中选择最佳匹配。'),
            'aiEpisodeGroupEnabled': ('false', '是否启用AI剧集组自动选择。启用后，当作品有TMDB ID但缺少剧集组时，使用AI自动选择最佳剧集组，实现等价集数映射。'),
            'aiEpisodeGroupPrompt': (ai_prompts.get('DEFAULT_AI_EPISODE_GROUP_SELECT_PROMPT', ''), 'AI剧集组选择提示词。用于指导AI从TMDB剧集组列表中选择最佳匹配。'),
            'aiCacheEnabled': ('true', '是否启用AI响应缓存。启用后，相同查询将直接返回缓存结果，降低API调用成本。'),
            'aiCacheTtl': ('3600', 'AI缓存过期时间(秒)。默认3600秒(1小时)。'),
            'aiCallTimeout': ('60', 'AI API单次请求超时时间（秒）。对于 o3/o4 等慢速推理模型，建议调高至 120~300。'),
            # 名称转换功能配置
            'nameConversionEnabled': ('false', '是否启用名称转换功能。启用后，搜索时自动将非中文名称转换为中文。'),
            'nameConversionT2SEnabled': ('false', '是否启用繁体自动转简体。启用后，搜索时自动将繁体中文标题转换为简体。'),
            'nameConversionSourcePriority': ('[{"key":"bangumi","enabled":true},{"key":"tmdb","enabled":true},{"key":"tvdb","enabled":true},{"key":"douban","enabled":true},{"key":"imdb","enabled":true}]', '名称转换元数据源优先级配置（JSON格式）'),
        })

    return configs
