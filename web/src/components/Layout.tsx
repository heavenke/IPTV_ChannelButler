import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  CalendarDays,
  ChevronDown,
  ChevronRight,
  CircleUserRound,
  House,
  Image,
  LogOut,
  Settings2,
  TvMinimalPlay,
} from 'lucide-react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { toast } from 'sonner'
import { Logo } from './Logo'
import { StatusDot } from './ui'
import { api } from '../lib/api'

const sections = [
  { label: '总览', icon: House, pages: [{ to: '/', label: '总览' }] },
  {
    label: 'IPTV 直播',
    icon: TvMinimalPlay,
    pages: [
      { to: '/live', label: '直播源管理' },
      { to: '/live/distribution', label: '直播分发' },
      { to: '/live/iptv', label: 'IPTV 采集' },
    ],
  },
  {
    label: 'EPG 节目单',
    icon: CalendarDays,
    pages: [
      { to: '/sources', label: '节目源' },
      { to: '/channels', label: '频道库' },
      { to: '/programs', label: '节目单' },
      { to: '/distribution', label: 'EPG 分发' },
    ],
  },
  {
    label: '频道台标',
    icon: Image,
    pages: [
      { to: '/logos', label: '台标库' },
      { to: '/logos/distribution', label: '台标分发' },
    ],
  },
  {
    label: '系统',
    icon: Settings2,
    pages: [
      { to: '/tasks', label: '任务与日志' },
      { to: '/settings', label: '系统设置' },
    ],
  },
]

export function Layout() {
  const { pathname } = useLocation()
  const queryClient = useQueryClient()
  const auth = useQuery({ queryKey: ['auth'], queryFn: api.authStatus })
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const section = sections.find(({ pages }) => pages.some(({ to }) => to === pathname))
  const page = section?.pages.find(({ to }) => to === pathname)
  const patrolEnabled = settings.data?.live_check_enabled

  async function logout() {
    try {
      await api.logout()
      await queryClient.invalidateQueries({ queryKey: ['auth'] })
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '退出登录失败')
    }
  }

  return (
    <div className="app-bg min-h-screen">
      <header className="console-header">
        <div className="console-nav">
          <Link to="/" className="console-brand" aria-label="频道管家首页">
            <Logo compact />
          </Link>
          <nav className="console-sections" aria-label="主导航">
            {sections.map(({ label, icon: Icon, pages }) => {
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
            {typeof patrolEnabled === 'boolean' && (
              <Link to="/settings" className="console-patrol" title="直播检测设置">
                <StatusDot tone={patrolEnabled ? 'mint' : 'muted'} />
                定时检测{patrolEnabled ? '已开启' : '已关闭'}
              </Link>
            )}
            <Link to="/tasks" className="icon-btn console-tasks" aria-label="任务与日志" title="任务与日志">
              <Activity size={16} />
            </Link>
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

      <main className="console-main">
        <div className="console-context">
          <nav className="console-breadcrumb" aria-label="面包屑">
            <Link to="/">
              <House size={13} aria-hidden="true" />
              首页
            </Link>
            {section && page && pathname !== '/' && (
              <>
                <ChevronRight size={13} aria-hidden="true" />
                <span>{section.label}</span>
                <ChevronRight size={13} aria-hidden="true" />
                <span aria-current="page">{page.label}</span>
              </>
            )}
          </nav>
          {section && section.pages.length > 1 && (
            <nav className="console-subnav" aria-label={`${section.label}子导航`}>
              {section.pages.map(({ to, label }) => (
                <NavLink key={to} to={to} end>{label}</NavLink>
              ))}
            </nav>
          )}
        </div>
        <Outlet />
      </main>
    </div>
  )
}
