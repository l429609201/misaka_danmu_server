import React from 'react'
import ReactDOM from 'react-dom/client'
import { App } from './App.jsx'
import './index.css'
import '@/styles/fonts/iconfont.css'
import './i18n'

import { router } from './general/Router.jsx'
import { RoutePaths } from './general/RoutePaths.jsx'
import { startupStatus } from './apis/initialization.js'

async function boot() {
  // 登录和业务布局挂载前先分流，网络错误不能当成首次安装。
  const status = await startupStatus().catch(() => 'offline')
  if (status !== 'ok') await router.navigate(RoutePaths.INITIALIZE, { replace: true })
  else if (location.pathname === RoutePaths.INITIALIZE) await router.navigate(RoutePaths.LOGIN, { replace: true })
  ReactDOM.createRoot(document.getElementById('root')).render(
    <React.StrictMode><App /></React.StrictMode>
  )
}
boot()
