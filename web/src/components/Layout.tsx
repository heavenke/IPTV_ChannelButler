import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CalendarDays,
  ClipboardList,
  ChevronDown,
  ChevronRight,
  CircleUserRound,
  House,
  Image,
  LibraryBig,
  LogOut,
  RadioTower,
  Settings2,
  Share2,
  TvMinimalPlay,
} from 'lucide-react'
import { Link, Outlet, useLocation } from 'react-router-dom'
import { toast } from 'sonner'
import { Logo } from './Logo'
import { SiteFooter } from './SiteFooter'
import { StatusDot } from './ui'
import { api } from '../lib/api'
import { channelLibraryPath } from '../lib/channelLibraryRoutes'
import { distributionTabs } from '../lib/distributionRoutes'
import { epgPages, taskPages } from '../lib/navigation'

const sections = [
  { label: '总览', icon: House, pages: [{ to: '/', label: '总览' }] },
  {
    label: 'IPTV 直播',
    icon: TvMinimalPlay,
    pages: [
      { to: '/live', label: '直播源管理' },
    ],
  },
  {
    label: 'EPG 节目单',
    icon: CalendarDays,
    pages: epgPages,
  },
  {
    label: '频道台标',
    icon: Image,
    pages: [{ to: '/logos', label: '台标库' }],
  },
  { label: '频道库', icon: LibraryBig, pages: [{ to: channelLibraryPath, label: '频道库' }] },
  {
    label: '任务管理',
    icon: ClipboardList,
    pages: taskPages,
  },
  { label: '分发管理', icon: Share2, pages: distributionTabs },
  { label: '系统', icon: Settings2, pages: [{ to: '/settings', label: '系统设置' }] },
]

const iptvSection = {
  label: 'IPTV 采集',
  icon: RadioTower,
  pages: [{ to: '/iptv', label: 'IPTV 采集' }],
}

export function Layout() {
  const { pathname } = useLocation()
  const queryClient = useQueryClient()
  const auth = useQuery({ queryKey: ['auth'], queryFn: api.authStatus })
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const iptvEnabled = settings.data?.iptv_collection_enabled ?? false
  const visibleSections = iptvEnabled ? [sections[0], iptvSection, ...sections.slice(1)] : sections
  const section = visibleSections.find(({ pages }) => pages.some(({ to }) => to === pathname))
  const page = section?.pages.find(({ to }) => to === pathname)
  const liveCheckEnabled = settings.data?.live_check_enabled

  async function logout() {
    try {
      await api.logout()
      await queryClient.invalidateQueries({ queryKey: ['auth'] })
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '退出登录失败')
    }
  }

  return (
    <div className="app-bg flex min-h-svh flex-col">
      <header className="console-header">
        <div className="console-nav">
          <Link to="/" className="console-brand" aria-label="频道管家首页">
            <Logo compact />
          </Link>
          <nav className="console-sections" aria-label="主导航" data-iptv={iptvEnabled}>
            {visibleSections.map(({ label, icon: Icon, pages }) => {
              const current = pages.some(({ to }) => to === pathname)
              return (
                <Link
                  key={label}
                  to={pages[0].to}
                  className="console-section"
                  aria-current={current ? (pages[0].to === pathname ? 'page' : 'location') : undefined}
                >
                  <Icon size={15} aria-hidden="true" />
                  {label}
                </Link>
              )
            })}
          </nav>
          <div className="console-account">
            {typeof liveCheckEnabled === 'boolean' && (
              <span className="console-detection-status">
                <StatusDot tone={liveCheckEnabled ? 'mint' : 'muted'} />
                定时检测{liveCheckEnabled ? '已开启' : '已关闭'}
              </span>
            )}
            <details key={pathname} className="console-profile">
              <summary aria-label="账号菜单" className="console-profile-trigger">
                <CircleUserRound size={17} aria-hidden="true" />
                <span>{auth.data?.username || '管理员'}</span>
                <ChevronDown size={12} aria-hidden="true" />
              </summary>
              <div className="console-profile-content">
                <button type="button" onClick={logout}>
                  <LogOut size={15} />
                  退出登录
                </button>
              </div>
            </details>
          </div>
        </div>
      </header>

      <main className="console-main flex-1">
        <div className="console-context">
          <nav className="console-breadcrumb" aria-label="面包屑">
            <Link to="/">
              <House size={13} aria-hidden="true" />
              首页
            </Link>
            {section && page && pathname !== '/' && (
              <>
                <ChevronRight size={13} aria-hidden="true" />
                {section.label !== page.label && (
                  <>
                    <span>{section.label}</span>
                    <ChevronRight size={13} aria-hidden="true" />
                  </>
                )}
                <span aria-current="page">{page.label}</span>
              </>
            )}
          </nav>
        </div>
        <Outlet />
      </main>
      <SiteFooter />
    </div>
  )
}
