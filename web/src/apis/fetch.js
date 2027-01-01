import axios from 'axios'
import Cookies from 'js-cookie'

const getURL = url => {
  // 开发环境使用 Vite 代理，生产环境使用相对路径
  const baseURL = '/'
  return { baseURL, url }
}

const instance = axios.create({
  headers: {
    'Content-Type': 'application/json',
  },
})

instance.interceptors.request.use(
  async config => {
    const token = Cookies.get('danmu_token')
    if (config.headers && !!token) {
      config.headers['Authorization'] = `Bearer ${token}`
    }
    return config
  },
  error => Promise.reject(error)
)

let pendingRenewal

export function renewWhitelistSession() {
  // 白名单由服务端判定；多个请求同时过期时只申请一次新会话。
  if (!pendingRenewal) {
    pendingRenewal = axios.post('/api/ui/auth/auto-login', null, { timeout: 10000 }).then(({ data }) => {
      if (!data?.accessToken || !(data.expiresIn > 0)) throw new Error('自动登录未返回有效会话')
      Cookies.set('danmu_token', data.accessToken, {
        expires: data.expiresIn / 1440, path: '/', secure: location.protocol === 'https:', sameSite: 'lax',
      })
      return data.accessToken
    }).finally(() => { pendingRenewal = undefined })
  }
  return pendingRenewal
}

export function goToLogin() {
  Cookies.remove('danmu_token', { path: '/' })
  if (location.pathname !== '/login') location.replace('/login')
}

instance.interceptors.response.use(
  res => res,
  async error => {
    const requestUrl = error.config?.url || ''
    const isAuthFlowRequest = [
      '/api/ui/auth/token',
      '/api/ui/auth/auto-login',
      '/api/ui/auth/mfa/verify',
      '/api/ui/auth/mfa/passkey/login/options',
      '/api/ui/auth/mfa/passkey/login/verify',
    ].some(url => requestUrl.includes(url))

    // 401 未授权：自动清理 token 并跳转登录页
    // 登录流程接口交给登录页自己处理，避免旧 token/自动跳转干扰正常登录。
    if (error.response?.status === 401 && !isAuthFlowRequest && location.pathname !== '/login' &&
        requestUrl.startsWith('/api/ui/')) {
      const config = error.config
      if (config._renewed) {
        goToLogin()
      } else {
        try {
          const current = Cookies.get('danmu_token')
          if (!current || config.headers?.Authorization === `Bearer ${current}`) {
            await renewWhitelistSession()
          }
          // 只重放读取请求，写操作不得因续期而重复执行。
          if (['get', 'head'].includes(config.method)) return instance({ ...config, _renewed: true })
        } catch {
          goToLogin()
        }
      }
    }

    const errorData = error.response?.data || {}
    // 统一转换为message字段,兼容FastAPI的detail字段和自定义的message字段
    const errorObj = {
      ...errorData,
      message: errorData.detail || errorData.message || '未知错误',
      code: error.response?.status
    }
    return Promise.reject(errorObj)
  }
)

const api = {
  get(url, data, other = { headers: {} }) {
    return instance({
      method: 'get',
      baseURL: getURL(url).baseURL,
      url: getURL(url).url,
      headers: { ...other.headers },
      params: data,
      signal: other.signal,
      // 二进制形象资源仍走统一鉴权与会话续期。
      responseType: other.responseType,
      timeout: other.timeout,
      onDownloadProgress: other.onDownloadProgress,
    })
  },
  post(url, data, other = { headers: {} }) {
    return instance({
      method: 'post',
      baseURL: getURL(url).baseURL,
      url: getURL(url).url,
      headers: { ...other.headers },
      data,
      signal: other.signal,
      timeout: other.timeout,
      // 同时支持上传和下载进度
      onUploadProgress: other.onUploadProgress,
      onDownloadProgress: other.onDownloadProgress,
    })
  },
  // patch/put/delete 与 post 类似，根据实际需求添加进度配置
  patch(url, data, other = { headers: {} }) {
    return instance({
      method: 'patch',
      baseURL: getURL(url).baseURL,
      url: getURL(url).url,
      headers: { ...other.headers },
      data,
      onUploadProgress: other.onUploadProgress,
      onDownloadProgress: other.onDownloadProgress,
    })
  },
  put(url, data, other = { headers: {} }) {
    return instance({
      method: 'put',
      baseURL: getURL(url).baseURL,
      url: getURL(url).url,
      headers: { ...other.headers },
      data,
      onUploadProgress: other.onUploadProgress,
      onDownloadProgress: other.onDownloadProgress,
    })
  },
  delete(url, data, other = { headers: {} }) {
    // 检查是否是config对象（包含params属性）
    const isConfig = data && typeof data === 'object' && (data.params || data.headers || data.data);
    if (isConfig) {
      return instance({
        method: 'delete',
        baseURL: getURL(url).baseURL,
        url: getURL(url).url,
        headers: { ...other.headers, ...(data.headers || {}) },
        params: data.params,
        data: data.data,
        onUploadProgress: data.onUploadProgress || other.onUploadProgress,
        onDownloadProgress: data.onDownloadProgress || other.onDownloadProgress,
      });
    } else {
      // 向后兼容：data作为请求体
      return instance({
        method: 'delete',
        baseURL: getURL(url).baseURL,
        url: getURL(url).url,
        headers: { ...other.headers },
        data,
        onUploadProgress: other.onUploadProgress,
        onDownloadProgress: other.onDownloadProgress,
      });
    }
  },
}

export default api
