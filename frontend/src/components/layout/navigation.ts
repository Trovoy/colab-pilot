import {
  Activity,
  BarChart3,
  Cpu,
  History,
  Layers,
  LayoutDashboard,
  Rocket,
  Send,
  Server,
  Settings,
  UserCircle2,
  type LucideIcon,
} from 'lucide-react'

export interface NavItem {
  path: string
  label: string
  shortLabel?: string
  icon: LucideIcon
  group: 'primary' | 'bottom'
}

export const NAV_ITEMS: NavItem[] = [
  { path: '/', label: '概览', icon: LayoutDashboard, group: 'primary' },
  { path: '/scheduler', label: 'GPU 调度', shortLabel: '调度', icon: Cpu, group: 'primary' },
  { path: '/sessions', label: '运行实例', shortLabel: '实例', icon: Server, group: 'primary' },
  { path: '/deploy', label: '应用部署', shortLabel: '部署', icon: Rocket, group: 'primary' },
  { path: '/templates', label: '部署模板', shortLabel: '模板', icon: Layers, group: 'primary' },
  { path: '/history', label: '历史记录', shortLabel: '历史', icon: History, group: 'primary' },
  { path: '/analytics', label: '数据分析', shortLabel: '分析', icon: BarChart3, group: 'primary' },
  { path: '/telegram', label: 'Telegram', icon: Send, group: 'bottom' },
  { path: '/account', label: '账号管理', icon: UserCircle2, group: 'bottom' },
  { path: '/settings', label: '系统设置', icon: Settings, group: 'bottom' },
]

export const PRIMARY_NAV = NAV_ITEMS.filter((item) => item.group === 'primary')
export const BOTTOM_NAV = NAV_ITEMS.filter((item) => item.group === 'bottom')
export const MOBILE_BAR_PATHS = ['/', '/scheduler', '/sessions', '/deploy']

export function getPageTitle(pathname: string): string {
  const exact = NAV_ITEMS.find((n) => n.path === pathname)
  if (exact) return exact.label
  const prefix = NAV_ITEMS.find((n) => n.path !== '/' && pathname.startsWith(n.path))
  return prefix?.label ?? 'Colab Pilot'
}

export { Activity }
