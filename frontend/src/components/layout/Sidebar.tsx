import { NavLink } from 'react-router-dom'
import { PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useUiStore } from '@/stores/uiStore'
import { BOTTOM_NAV, PRIMARY_NAV, type NavItem } from './navigation'

function BrandMark() {
  return (
    <svg viewBox="0 0 32 32" className="h-6 w-6 shrink-0" aria-hidden="true">
      <rect width="32" height="32" rx="7" fill="var(--bg-elevated)" stroke="var(--border-default)" />
      <path
        d="M9.5 11.25C9.5 10.28 10.28 9.5 11.25 9.5H17.5C18.47 9.5 19.25 10.28 19.25 11.25V13H13V19H19.25V20.75C19.25 21.72 18.47 22.5 17.5 22.5H11.25C10.28 22.5 9.5 21.72 9.5 20.75V11.25Z"
        fill="var(--text-primary)"
      />
      <rect x="17" y="14.5" width="5.5" height="3" rx="0.75" fill="var(--accent)" />
      <circle cx="21" cy="11.25" r="1.25" fill="var(--accent)" />
    </svg>
  )
}

function SidebarLink({ item, collapsed }: { item: NavItem; collapsed: boolean }) {
  const Icon = item.icon
  return (
    <NavLink
      to={item.path}
      end={item.path === '/'}
      title={collapsed ? item.label : undefined}
      className={({ isActive }) =>
        cn(
          'group flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium transition-colors',
          collapsed && 'justify-center px-0',
          isActive
            ? 'bg-accent-muted text-text-primary'
            : 'text-text-secondary hover:bg-bg-subtle hover:text-text-primary',
        )
      }
    >
      {({ isActive }) => (
        <>
          <Icon
            className={cn(
              'h-4 w-4 shrink-0 transition-colors',
              isActive ? 'text-accent' : 'text-text-tertiary group-hover:text-text-secondary',
            )}
            aria-hidden="true"
          />
          {!collapsed ? <span className="truncate">{item.label}</span> : null}
        </>
      )}
    </NavLink>
  )
}

export function Sidebar() {
  const collapsed = useUiStore((s) => s.sidebarCollapsed)
  const toggleSidebar = useUiStore((s) => s.toggleSidebar)

  return (
    <aside
      aria-label="主导航栏"
      className={cn(
        'sticky top-0 hidden h-dvh overflow-hidden lg:flex lg:flex-col lg:shrink-0 border-r border-border-subtle bg-bg-surface transition-[width] duration-200',
        collapsed ? 'w-[60px]' : 'w-[228px]',
      )}
    >
      <div
        className={cn(
          'flex h-13 shrink-0 items-center border-b border-border-subtle px-3',
          collapsed ? 'justify-center' : 'justify-between',
        )}
      >
        {collapsed ? (
          <button
            type="button"
            onClick={toggleSidebar}
            title="展开导航栏"
            aria-label="展开导航栏"
            className="flex h-8 w-8 items-center justify-center rounded-md text-text-secondary hover:bg-bg-subtle hover:text-text-primary cursor-pointer"
          >
            <PanelLeftOpen className="h-4 w-4" />
          </button>
        ) : (
          <>
            <div className="flex items-center gap-2.5 overflow-hidden">
              <BrandMark />
              <span className="truncate text-sm font-semibold tracking-[-0.02em] text-text-primary">
                Colab Pilot
              </span>
            </div>
            <button
              type="button"
              onClick={toggleSidebar}
              title="收起导航栏"
              aria-label="收起导航栏"
              className="rounded-md p-1 text-text-tertiary hover:bg-bg-subtle hover:text-text-primary cursor-pointer"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          </>
        )}
      </div>

      <nav className="flex min-h-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2.5 py-3">
          {PRIMARY_NAV.map((item) => (
            <SidebarLink key={item.path} item={item} collapsed={collapsed} />
          ))}
        </div>

        <div className="shrink-0 space-y-0.5 border-t border-border-subtle px-2.5 py-3">
          {BOTTOM_NAV.map((item) => (
            <SidebarLink key={item.path} item={item} collapsed={collapsed} />
          ))}
        </div>
      </nav>
    </aside>
  )
}
