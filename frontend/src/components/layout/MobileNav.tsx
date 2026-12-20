import { NavLink } from 'react-router-dom'
import { MoreHorizontal, X } from 'lucide-react'
import { Badge } from '@/components/ui/Badge'
import { IS_MOCK_MODE } from '@/lib/env'
import { cn } from '@/lib/utils'
import { useUiStore } from '@/stores/uiStore'
import { BOTTOM_NAV, MOBILE_BAR_PATHS, PRIMARY_NAV } from './navigation'

export function MobileBottomNav() {
  const setDrawerOpen = useUiStore((s) => s.setMobileDrawerOpen)
  const barItems = PRIMARY_NAV.filter((item) => MOBILE_BAR_PATHS.includes(item.path))

  return (
    <nav
      aria-label="移动端底部导航"
      className="pb-safe fixed inset-x-0 bottom-0 z-30 border-t border-border-subtle bg-bg-surface/95 backdrop-blur-xs lg:hidden"
    >
      <div className="grid grid-cols-5">
        {barItems.map((item) => {
          const Icon = item.icon
          return (
            <NavLink
              key={item.path}
              to={item.path}
              end={item.path === '/'}
              className={({ isActive }) =>
                cn(
                  'flex min-h-[54px] flex-col items-center justify-center gap-1 text-[10px] font-medium transition-colors',
                  isActive ? 'text-accent' : 'text-text-tertiary',
                )
              }
            >
              <Icon className="h-4.5 w-4.5" aria-hidden="true" />
              <span>{item.shortLabel ?? item.label}</span>
            </NavLink>
          )
        })}
        <button
          type="button"
          onClick={() => setDrawerOpen(true)}
          className="flex min-h-[54px] flex-col items-center justify-center gap-1 text-[10px] font-medium text-text-tertiary hover:text-text-primary"
        >
          <MoreHorizontal className="h-4.5 w-4.5" aria-hidden="true" />
          <span>更多</span>
        </button>
      </div>
    </nav>
  )
}

export function MobileDrawer() {
  const open = useUiStore((s) => s.mobileDrawerOpen)
  const setOpen = useUiStore((s) => s.setMobileDrawerOpen)

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="导航抽屉">
      <div
        className="fixed inset-0 bg-black/65"
        onClick={() => setOpen(false)}
        aria-hidden="true"
      />
      <div className="pt-safe pb-safe fixed inset-y-0 left-0 flex w-72 max-w-[82vw] flex-col border-r border-border-default bg-bg-surface shadow-xl">
        <div className="flex h-13 items-center justify-between border-b border-border-subtle px-4">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold text-text-primary">Colab Pilot</span>
            {IS_MOCK_MODE ? <Badge tone="warn">Mock</Badge> : null}
          </div>
          <button
            type="button"
            onClick={() => setOpen(false)}
            aria-label="关闭菜单"
            className="flex h-8 w-8 items-center justify-center rounded-md text-text-tertiary hover:bg-bg-subtle hover:text-text-primary"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto px-3 py-3">
          <div className="space-y-0.5">
            {PRIMARY_NAV.map((item) => {
              const Icon = item.icon
              return (
                <NavLink
                  key={item.path}
                  to={item.path}
                  end={item.path === '/'}
                  onClick={() => setOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      'flex min-h-[42px] items-center gap-3 rounded-md px-3 text-sm font-medium',
                      isActive
                        ? 'bg-accent-muted text-text-primary'
                        : 'text-text-secondary hover:bg-bg-subtle hover:text-text-primary',
                    )
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{item.label}</span>
                </NavLink>
              )
            })}
          </div>
          <div className="mt-4 space-y-0.5 border-t border-border-subtle pt-3">
            {BOTTOM_NAV.map((item) => {
              const Icon = item.icon
              return (
                <NavLink
                  key={item.path}
                  to={item.path}
                  onClick={() => setOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      'flex min-h-[42px] items-center gap-3 rounded-md px-3 text-sm font-medium',
                      isActive
                        ? 'bg-accent-muted text-text-primary'
                        : 'text-text-secondary hover:bg-bg-subtle hover:text-text-primary',
                    )
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{item.label}</span>
                </NavLink>
              )
            })}
          </div>
        </nav>
      </div>
    </div>
  )
}
