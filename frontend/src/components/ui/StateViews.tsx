import * as React from 'react'
import { AlertCircle, Clock, Inbox, RefreshCw } from 'lucide-react'
import { Button } from './Button'
import { Skeleton } from './Skeleton'

export function EmptyState({
  title,
  description,
  icon,
  action,
}: {
  title: string
  description: string
  icon?: React.ReactNode
  action?: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-border-default bg-bg-surface/60 px-6 py-12 text-center">
      <div className="mb-3 flex h-9 w-9 items-center justify-center rounded-md border border-border-default bg-bg-subtle text-text-tertiary">
        {icon ?? <Inbox className="h-4 w-4" />}
      </div>
      <p className="text-sm font-medium text-text-primary">{title}</p>
      <p className="mt-1 max-w-sm text-xs text-text-tertiary">{description}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  )
}

export function ErrorState({
  title = '数据加载失败',
  message,
  onRetry,
}: {
  title?: string
  message?: string
  onRetry?: () => void
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center rounded-lg border border-status-danger/30 bg-status-danger-bg px-6 py-10 text-center"
    >
      <AlertCircle className="mb-2.5 h-5 w-5 text-status-danger" aria-hidden="true" />
      <p className="text-sm font-medium text-text-primary">{title}</p>
      <p className="mt-1 max-w-md text-xs text-text-secondary">
        {message || '无法连接后端服务或请求超时，请检查后端状态后重试。'}
      </p>
      {onRetry ? (
        <Button variant="secondary" size="sm" className="mt-4" onClick={onRetry}>
          <RefreshCw className="h-3.5 w-3.5" />
          重新加载
        </Button>
      ) : null}
    </div>
  )
}

export function StaleDataBanner({
  updatedAt,
  onRefresh,
  isFetching,
}: {
  updatedAt?: string | null
  onRefresh: () => void
  isFetching?: boolean
}) {
  const [nowMs, setNowMs] = React.useState<number | null>(null)

  React.useEffect(() => {
    const update = () => setNowMs(Date.now())
    update()
    const id = setInterval(update, 30_000)
    return () => clearInterval(id)
  }, [updatedAt])

  if (!updatedAt || nowMs === null) return null
  const ageSec = Math.floor((nowMs - new Date(updatedAt).getTime()) / 1000)
  if (ageSec < 90) return null

  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-md border border-status-warn/30 bg-status-warn-bg px-3 py-2 text-xs text-status-warn">
      <div className="flex items-center gap-2">
        <Clock className="h-3.5 w-3.5 shrink-0" />
        <span>当前页面数据可能已过期（超过 {Math.floor(ageSec / 60)} 分钟未同步）。</span>
      </div>
      <Button variant="outline" size="sm" onClick={onRefresh} loading={isFetching}>
        立即刷新
      </Button>
    </div>
  )
}

export function PageLoadingSkeleton({ cards = 4 }: { cards?: number }) {
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {Array.from({ length: cards }).map((_, i) => (
          <div key={i} className="rounded-lg border border-border-subtle bg-bg-surface p-4">
            <Skeleton className="h-3 w-20" />
            <Skeleton className="mt-3 h-7 w-28" />
            <Skeleton className="mt-2 h-3 w-24" />
          </div>
        ))}
      </div>
      <div className="rounded-lg border border-border-subtle bg-bg-surface p-4">
        <Skeleton className="h-4 w-36" />
        <Skeleton className="mt-4 h-52 w-full" />
      </div>
    </div>
  )
}
