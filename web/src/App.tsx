import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, RefreshCw } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { LogoMark } from './components/Logo'
import { Skeleton } from './components/ui'
import { api } from './lib/api'
import { LoginPage, SetupPage } from './pages/AuthPages'
import { ChannelsPage } from './pages/ChannelsPage'
import { DistributionPage } from './pages/DistributionPage'
import { LiveDistributionPage } from './pages/LiveDistributionPage'
import { IptvPage } from './pages/IptvPage'
import { LogoDistributionPage } from './pages/LogoDistributionPage'
import { LogosPage } from './pages/LogosPage'
import { OverviewPage } from './pages/OverviewPage'
import { ProgramsPage } from './pages/ProgramsPage'
import { SettingsPage } from './pages/SettingsPage'
import { SourcesPage } from './pages/SourcesPage'
import { TasksPage } from './pages/TasksPage'

const LivePage = lazy(() => import('./pages/LivePage'))

function Splash() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-ink-950">
      <div className="flex flex-col items-center gap-5">
        <div className="animate-pulse-soft">
          <LogoMark size={54} />
        </div>
        <div className="text-center">
          <div className="font-display text-lg tracking-tight text-white/80">频道管家</div>
          <div className="mt-1 text-xs tracking-[0.12em] text-white/45">正在打开控制台</div>
        </div>
      </div>
    </div>
  )
}

export function App() {
  const queryClient = useQueryClient()
  const auth = useQuery({ queryKey: ['auth'], queryFn: api.authStatus })

  if (auth.isLoading) return <Splash />

  if (auth.isError) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-ink-950 px-6">
        <div className="max-w-sm text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-signal-rose/20 bg-signal-rose/10 text-rose-200">
            <Activity className="h-5 w-5" />
          </div>
          <h1 className="mt-5 font-display text-2xl text-white">无法连接服务</h1>
          <p className="mt-2 text-sm leading-6 text-white/58">
            请检查后端容器和数据库是否已启动，然后重试。
          </p>
          <button
            type="button"
            className="btn-ghost mt-6"
            onClick={() => queryClient.invalidateQueries({ queryKey: ['auth'] })}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            重试连接
          </button>
        </div>
      </div>
    )
  }

  if (auth.data?.needs_setup) return <SetupPage />
  if (!auth.data?.authenticated) return <LoginPage />

  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<OverviewPage />} />
        <Route path="sources" element={<SourcesPage />} />
        <Route path="tasks" element={<TasksPage />} />
        <Route path="channels" element={<ChannelsPage />} />
        <Route path="programs" element={<ProgramsPage />} />
        <Route path="distribution" element={<DistributionPage />} />
        <Route
          path="live"
          element={(
            <Suspense fallback={<Skeleton className="h-80" />}>
              <LivePage />
            </Suspense>
          )}
        />
        <Route path="live/distribution" element={<LiveDistributionPage />} />
        <Route path="live/iptv" element={<IptvPage />} />
        <Route path="logos" element={<LogosPage />} />
        <Route path="logos/distribution" element={<LogoDistributionPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}
