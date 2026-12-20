import * as React from 'react'
import * as Popover from '@radix-ui/react-popover'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, KeyRound, LogOut, Menu, Moon, Sun, Wifi, WifiOff } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'
import { toast } from 'sonner'
import { api, queryKeys } from '@/api/endpoints'
import { realtimeClient } from '@/api/wsClient'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Dialog, DialogContent } from '@/components/ui/Dialog'
import { Input, Label } from '@/components/ui/Input'
import { IS_MOCK_MODE } from '@/lib/env'
import { cn, formatRelativeTime } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useUiStore } from '@/stores/uiStore'
import { getPageTitle } from './navigation'

export function TopHeader() {
  const { pathname } = useLocation()
  const title = getPageTitle(pathname)
  const queryClient = useQueryClient()

  const theme = useUiStore((s) => s.theme)
  const toggleTheme = useUiStore((s) => s.toggleTheme)
  const wsState = useUiStore((s) => s.wsState)
  const notifications = useUiStore((s) => s.notifications)
  const markAllRead = useUiStore((s) => s.markAllNotificationsRead)
  const setMobileDrawerOpen = useUiStore((s) => s.setMobileDrawerOpen)

  const operatorToken = useAuthStore((s) => s.operatorToken)
  const authenticated = useAuthStore((s) => s.authenticated)
  const authModalOpen = useAuthStore((s) => s.authModalOpen)
  const lastAuthError = useAuthStore((s) => s.lastAuthError)
  const setOperatorToken = useAuthStore((s) => s.setOperatorToken)
  const setAuthModalOpen = useAuthStore((s) => s.setAuthModalOpen)
  const markLoggedOut = useAuthStore((s) => s.markLoggedOut)
  const [tokenDraft, setTokenDraft] = React.useState('')
  const [loggingOut, setLoggingOut] = React.useState(false)

  const handleLogout = async () => {
    setLoggingOut(true)
    try {
      await api.logoutSession()
    } catch {
      // ignore network error on logout; still clear local session
    } finally {
      realtimeClient.disconnect()
      queryClient.clear()
      markLoggedOut()
      setLoggingOut(false)
      toast.info('已退出登录')
    }
  }

  const unreadCount = notifications.filter((n) => !n.read).length

  const { data: health } = useQuery({
    queryKey: queryKeys.health,
    queryFn: () => api.getHealth(),
    refetchInterval: 30_000,
  })

  const { data: accountsPage } = useQuery({
    queryKey: queryKeys.accounts,
    queryFn: () => api.getAccounts(),
  })

  const primaryAccount = accountsPage?.items[0] ?? null

  const connBadge =
    wsState === 'connected'
      ? { tone: 'active' as const, label: '后端已连接', icon: Wifi }
      : wsState === 'reconnecting'
        ? { tone: 'warn' as const, label: '重连中', icon: Wifi }
        : wsState === 'auth_failed'
          ? { tone: 'danger' as const, label: '认证失败', icon: WifiOff }
          : { tone: 'danger' as const, label: '未连接', icon: WifiOff }

  const ConnIcon = connBadge.icon

  const providerBadge =
    health?.provider === 'colab'
      ? { tone: 'active' as const, label: 'Provider: Colab' }
      : health?.provider === 'mock'
        ? { tone: 'warn' as const, label: 'Provider: Mock' }
        : health?.provider === 'disabled'
          ? { tone: 'danger' as const, label: 'Provider: Disabled' }
          : null

  return (
    <>
      <header className="pt-safe sticky top-0 z-30 border-b border-border-subtle bg-bg-surface/95 backdrop-blur-xs">
        <div className="flex h-13 items-center justify-between gap-2 px-4 sm:px-6 lg:px-8">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setMobileDrawerOpen(true)}
              aria-label="打开导航菜单"
              className="flex h-9 w-9 items-center justify-center rounded-md text-text-secondary hover:bg-bg-subtle hover:text-text-primary lg:hidden"
            >
              <Menu className="h-4.5 w-4.5" />
            </button>
            <h1 className="truncate text-sm font-semibold tracking-[-0.01em] text-text-primary sm:text-[15px]">
              {title}
            </h1>
            {IS_MOCK_MODE ? (
              <Badge tone="warn" className="hidden sm:inline-flex">
                前端 Mock 模式
              </Badge>
            ) : providerBadge ? (
              <Badge tone={providerBadge.tone} className="hidden sm:inline-flex">
                {providerBadge.label}
              </Badge>
            ) : null}
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2">
            {/* Operator Bearer Token Trigger (for real backend mode) */}
            {!IS_MOCK_MODE ? (
              <Button
                variant={operatorToken ? 'ghost' : 'outline'}
                size="sm"
                onClick={() => setAuthModalOpen(true)}
                title="设置管理端 Operator Bearer Token（仅保存在内存中）"
              >
                <KeyRound className="h-3.5 w-3.5" />
                <span className="hidden md:inline">
                  {operatorToken ? '令牌已配置' : '配置令牌'}
                </span>
              </Button>
            ) : null}

            {/* Backend / WS status */}
            <Badge tone={connBadge.tone} dot pulse={wsState === 'reconnecting'}>
              <ConnIcon className="hidden h-3 w-3 sm:inline" aria-hidden="true" />
              <span className="hidden sm:inline">{connBadge.label}</span>
              <span className="sm:hidden">{wsState === 'connected' ? '在线' : '离线'}</span>
            </Badge>

            {/* Notifications */}
            <Popover.Root>
              <Popover.Trigger asChild>
                <button
                  type="button"
                  aria-label="消息通知"
                  className="relative flex h-8 w-8 items-center justify-center rounded-md text-text-secondary hover:bg-bg-subtle hover:text-text-primary cursor-pointer"
                >
                  <Bell className="h-4 w-4" />
                  {unreadCount > 0 ? (
                    <span className="mono-num absolute right-1 top-1 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-accent px-1 text-[9px] font-semibold text-white">
                      {unreadCount}
                    </span>
                  ) : null}
                </button>
              </Popover.Trigger>
              <Popover.Portal>
                <Popover.Content
                  align="end"
                  sideOffset={8}
                  className="z-50 w-80 max-w-[calc(100vw-1.5rem)] rounded-lg border border-border-default bg-bg-surface shadow-lg"
                >
                  <div className="flex items-center justify-between border-b border-border-subtle px-3.5 py-2.5">
                    <span className="text-xs font-semibold text-text-primary">消息通知</span>
                    {unreadCount > 0 ? (
                      <Button variant="ghost" size="sm" onClick={markAllRead}>
                        全部已读
                      </Button>
                    ) : null}
                  </div>
                  <div className="max-h-72 overflow-y-auto divide-y divide-border-subtle">
                    {notifications.length === 0 ? (
                      <p className="py-8 text-center text-xs text-text-tertiary">暂无通知</p>
                    ) : (
                      notifications.map((n) => (
                        <div
                          key={n.id}
                          className={cn(
                            'px-3.5 py-2.5 text-xs',
                            !n.read && 'bg-accent-muted/40',
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-text-primary">{n.title}</span>
                            <span className="shrink-0 text-[11px] text-text-tertiary">
                              {formatRelativeTime(n.createdAt)}
                            </span>
                          </div>
                          <p className="mt-1 text-text-secondary leading-relaxed">{n.body}</p>
                        </div>
                      ))
                    )}
                  </div>
                </Popover.Content>
              </Popover.Portal>
            </Popover.Root>

            {/* Current Google Account */}
            <Link
              to="/account"
              className="hidden md:flex items-center gap-2 rounded-md border border-border-subtle bg-bg-subtle/70 px-2.5 py-1 text-xs text-text-secondary hover:border-border-default hover:text-text-primary transition-colors"
            >
              <span className="flex h-4.5 w-4.5 items-center justify-center rounded-full bg-accent-muted text-[10px] font-semibold text-accent">
                {(primaryAccount?.email ?? 'G').slice(0, 1).toUpperCase()}
              </span>
              <span className="max-w-[140px] truncate">
                {!primaryAccount || primaryAccount.status !== 'connected'
                  ? '未授权 Google'
                  : primaryAccount.email ?? primaryAccount.id}
              </span>
            </Link>

            {/* Theme Toggle */}
            <button
              type="button"
              onClick={toggleTheme}
              aria-label={theme === 'dark' ? '切换浅色主题' : '切换深色主题'}
              className="flex h-8 w-8 items-center justify-center rounded-md text-text-secondary hover:bg-bg-subtle hover:text-text-primary cursor-pointer"
            >
              {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            {/* Logout button */}
            {!IS_MOCK_MODE || authenticated ? (
              <Button
                variant="ghost"
                size="sm"
                loading={loggingOut}
                onClick={() => void handleLogout()}
                title="退出登录"
                aria-label="退出登录"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">退出登录</span>
              </Button>
            ) : null}
          </div>
        </div>
      </header>

      {/* In-memory Operator Token Modal */}
      <Dialog open={authModalOpen} onOpenChange={setAuthModalOpen}>
        <DialogContent
          title="管理端身份认证 (Operator Bearer Token)"
          description="令牌仅保存在当前浏览器页面内存中，刷新页面后需重新输入，绝不写入 localStorage。"
        >
          {lastAuthError ? (
            <div className="mb-3 rounded-md border border-status-danger/30 bg-status-danger-bg px-3 py-2 text-xs text-status-danger">
              {lastAuthError}
            </div>
          ) : null}
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault()
              if (!tokenDraft.trim()) return
              setOperatorToken(tokenDraft)
              setTokenDraft('')
              realtimeClient.reconnectNow()
              void queryClient.invalidateQueries()
              toast.success('已设置管理端认证令牌')
            }}
          >
            <div>
              <Label htmlFor="op-token">Operator Bearer Token</Label>
              <Input
                id="op-token"
                type="password"
                autoComplete="off"
                placeholder="输入后端管理端 Bearer Token"
                value={tokenDraft}
                onChange={(e) => setTokenDraft(e.target.value)}
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="secondary"
                onClick={() => setAuthModalOpen(false)}
              >
                取消
              </Button>
              <Button type="submit" variant="primary" disabled={!tokenDraft.trim()}>
                应用令牌
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  )
}
