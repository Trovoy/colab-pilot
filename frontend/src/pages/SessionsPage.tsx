import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Lock,
  Power,
  RefreshCw,
  Shield,
  Terminal,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { api, queryKeys } from '@/api/endpoints'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { LogViewer } from '@/components/ui/LogViewer'
import { ProgressBar } from '@/components/ui/Progress'
import {
  EmptyState,
  ErrorState,
  PageLoadingSkeleton,
  StaleDataBanner,
} from '@/components/ui/StateViews'
import {
  cn,
  formatCountdown,
  formatCu,
  formatCuRate,
  formatDateTime,
  formatDurationSeconds,
  formatNumber,
  formatRelativeTime,
} from '@/lib/utils'
import type { HealthProvider, Metrics, MetricsSource, RateSource, Session } from '@/types/api'

const METRICS_STALE_SECONDS = 60

function formatMetricsSource(
  source: MetricsSource | undefined,
  provider?: HealthProvider,
): { label: string; tone: 'active' | 'warn' | 'neutral' } {
  if (source === 'operator_ssh') {
    return { label: '手动 SSH 映射 (operator_ssh · 仅展示)', tone: 'warn' }
  }
  if (source === 'mock') {
    return { label: '模拟采样 (mock)', tone: 'warn' }
  }
  if (!source && provider === 'mock') {
    return { label: '旧版模拟快照 (legacy mock)', tone: 'warn' }
  }
  return { label: '监控来源未知 / 不可用', tone: 'neutral' }
}

function isMetricsStale(metrics: Metrics | null | undefined, nowMs: number): boolean {
  if (!metrics?.sampled_at) return false
  return Math.floor((nowMs - new Date(metrics.sampled_at).getTime()) / 1000) > METRICS_STALE_SECONDS
}

const RATE_SOURCE_LABEL: Record<RateSource, string> = {
  estimated: '估算',
  measured: '实测',
  provider_reported: '平台回报',
  unavailable: '不可用',
}

function getDeadlineCountdown(session: Session, nowMs: number): {
  label: string
  seconds: number | null
} {
  const candidates: Array<{ label: string; ms: number }> = []
  if (session.claim_by) {
    candidates.push({ label: '接管截止', ms: new Date(session.claim_by).getTime() })
  }
  if (session.stop_at) {
    candidates.push({ label: '自动停止', ms: new Date(session.stop_at).getTime() })
  }
  if (candidates.length === 0) return { label: '自动停止', seconds: null }
  candidates.sort((a, b) => a.ms - b.ms)
  const earliest = candidates[0]
  return {
    label: earliest.label,
    seconds: Math.max(0, Math.floor((earliest.ms - nowMs) / 1000)),
  }
}

export function SessionsPage() {
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = React.useState<string | null>(null)
  const [stopTarget, setStopTarget] = React.useState<Session | null>(null)
  const [nowMs, setNowMs] = React.useState(() => Date.now())

  React.useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])

  const { data: health } = useQuery({
    queryKey: queryKeys.health,
    queryFn: () => api.getHealth(),
  })

  const {
    data: sessionsPage,
    isLoading,
    isError,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: queryKeys.sessions,
    queryFn: () => api.getSessions(),
    refetchInterval: 15_000,
  })

  const sessions = React.useMemo(() => sessionsPage?.items ?? [], [sessionsPage])

  const activeSession = React.useMemo(() => {
    if (sessions.length === 0) return null
    return sessions.find((s) => s.id === selectedId) ?? sessions[0]
  }, [sessions, selectedId])

  // Poll GET /api/v1/sessions/{id}/metrics every 15s while visible (no WS event for sidecar files)
  const metricsQuery = useQuery({
    queryKey: queryKeys.sessionMetrics(activeSession?.id ?? 'none'),
    queryFn: () => api.getSessionMetrics(activeSession!.id),
    enabled: Boolean(activeSession?.id),
    refetchInterval: 15_000,
  })

  const { data: logsPage } = useQuery({
    queryKey: queryKeys.sessionLogs(activeSession?.id ?? 'none'),
    queryFn: () => api.getSessionLogs(activeSession!.id),
    enabled: Boolean(activeSession?.id),
    refetchInterval: 8000,
  })

  const claimMutation = useMutation({
    mutationFn: (id: string) => api.claimSession(id),
    onSuccess: () => {
      toast.success('已确认接管实例，claim_by 倒计时已清除')
      void queryClient.invalidateQueries({ queryKey: queryKeys.sessions })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '接管失败'),
  })

  const extendMutation = useMutation({
    mutationFn: ({ id, minutes }: { id: string; minutes: number }) =>
      api.extendSession(id, { minutes }),
    onSuccess: (_, vars) => {
      toast.success(`已延长运行时间 +${vars.minutes} 分钟`)
      void queryClient.invalidateQueries({ queryKey: queryKeys.sessions })
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '延长时间失败'),
  })

  const stopMutation = useMutation({
    mutationFn: (id: string) => api.stopSession(id),
    onSuccess: () => {
      setStopTarget(null)
      toast.info('实例已进入 releasing 状态，等待远端确认释放')
      void queryClient.invalidateQueries({ queryKey: queryKeys.sessions })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '停止实例失败'),
  })

  if (isLoading) return <PageLoadingSkeleton cards={3} />
  if (isError || !sessionsPage) return <ErrorState onRetry={() => void refetch()} />

  if (sessions.length === 0) {
    return (
      <EmptyState
        title="当前没有运行中的 GPU 实例"
        description="您可以前往 GPU 调度页面申请新实例。"
        action={
          <Button asChild variant="primary">
            <Link to="/scheduler">前往 GPU 调度</Link>
          </Button>
        }
      />
    )
  }

  const isPilotOwned = activeSession?.ownership === 'pilot'
  const canMutate =
    isPilotOwned &&
    activeSession !== null &&
    activeSession.status !== 'releasing' &&
    activeSession.status !== 'released' &&
    activeSession.status !== 'unknown'

  const liveMetrics = metricsQuery.data ?? activeSession?.metrics ?? null
  const metricsSourceInfo = formatMetricsSource(liveMetrics?.source, health?.provider)
  const metricsExpired =
    metricsQuery.isError || isMetricsStale(liveMetrics, nowMs)

  const vramTotalGb =
    liveMetrics?.vram_total_mib != null
      ? liveMetrics.vram_total_mib / 1024
      : null
  const vramUsedGb =
    liveMetrics?.vram_used_mib != null
      ? liveMetrics.vram_used_mib / 1024
      : null

  return (
    <div className="space-y-4">
      <StaleDataBanner
        updatedAt={activeSession?.metrics.sampled_at}
        onRefresh={() => void refetch()}
        isFetching={isFetching}
      />

      {/* Sessions Table / Mobile Cards */}
      <Panel>
        <PanelHeader
          title={`运行实例 (${sessions.length})`}
          description="仅 ownership=pilot 的实例支持接管、延长与停止；external/unknown 实例严格只读"
        />

        <div className="hidden overflow-x-auto md:block">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-border-subtle bg-bg-subtle/50 text-[11px] text-text-tertiary">
              <tr>
                <th className="px-4 py-2.5 font-medium">实例 ID</th>
                <th className="px-4 py-2.5 font-medium">归属</th>
                <th className="px-4 py-2.5 font-medium">GPU</th>
                <th className="px-4 py-2.5 font-medium">状态</th>
                <th className="px-4 py-2.5 font-medium">区域</th>
                <th className="px-4 py-2.5 font-medium text-right">运行时间</th>
                <th className="px-4 py-2.5 font-medium text-right">消耗速率</th>
                <th className="px-4 py-2.5 font-medium text-right">估算消费</th>
                <th className="px-4 py-2.5 font-medium text-right">截止倒计时</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-subtle">
              {sessions.map((session) => {
                const isSelected = activeSession?.id === session.id
                const deadline = getDeadlineCountdown(session, nowMs)
                return (
                  <tr
                    key={session.id}
                    onClick={() => setSelectedId(session.id)}
                    className={cn(
                      'cursor-pointer transition-colors',
                      isSelected ? 'bg-accent-muted/40' : 'hover:bg-bg-subtle/40',
                    )}
                  >
                    <td className="mono-num px-4 py-2.5 font-medium text-text-primary">
                      {session.id}
                    </td>
                    <td className="px-4 py-2.5">
                      <Badge
                        tone={session.ownership === 'pilot' ? 'active' : 'neutral'}
                      >
                        {session.ownership}
                      </Badge>
                    </td>
                    <td className="px-4 py-2.5 text-text-secondary">
                      {session.gpu ?? '未知'}
                    </td>
                    <td className="px-4 py-2.5">
                      <Badge
                        tone={
                          session.status === 'active'
                            ? 'active'
                            : session.status === 'unclaimed' ||
                                session.status === 'releasing'
                              ? 'warn'
                              : 'neutral'
                        }
                        dot
                      >
                        {session.status}
                      </Badge>
                    </td>
                    <td className="mono-num px-4 py-2.5 text-text-tertiary">
                      {session.region ?? '未知'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-text-secondary">
                      {session.uptime_seconds !== null
                        ? formatDurationSeconds(session.uptime_seconds)
                        : '不可用'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-text-secondary">
                      {session.rate.cu_per_hour !== null
                        ? `${formatCuRate(session.rate.cu_per_hour)} (${RATE_SOURCE_LABEL[session.rate.source]})`
                        : '不可用'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-text-primary">
                      {session.estimated_cu !== null
                        ? formatCu(session.estimated_cu)
                        : '不可用'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-accent">
                      {deadline.seconds !== null
                        ? `${deadline.label} ${formatCountdown(deadline.seconds)}`
                        : '--'}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>

        {/* Mobile Cards */}
        <div className="divide-y divide-border-subtle md:hidden">
          {sessions.map((session) => {
            const isSelected = activeSession?.id === session.id
            const deadline = getDeadlineCountdown(session, nowMs)
            return (
              <button
                key={session.id}
                type="button"
                onClick={() => setSelectedId(session.id)}
                className={cn(
                  'w-full px-4 py-3 text-left text-xs transition-colors',
                  isSelected ? 'bg-accent-muted/35' : 'hover:bg-bg-subtle/40',
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="mono-num font-semibold text-text-primary">
                    {session.id}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <Badge tone={session.ownership === 'pilot' ? 'active' : 'neutral'}>
                      {session.ownership}
                    </Badge>
                    <Badge tone="neutral">{session.gpu ?? '未知'}</Badge>
                  </div>
                </div>
                <div className="mono-num mt-1.5 flex items-center justify-between text-text-secondary">
                  <span>{session.region ?? '未知区域'}</span>
                  <span>
                    {session.rate.cu_per_hour !== null
                      ? formatCuRate(session.rate.cu_per_hour)
                      : '费率不可用'}
                  </span>
                </div>
                <div className="mono-num mt-1 flex items-center justify-between text-[11px] text-text-tertiary">
                  <span>状态：{session.status}</span>
                  <span className="text-accent">
                    {deadline.seconds !== null
                      ? `${deadline.label} ${formatCountdown(deadline.seconds)}`
                      : '--'}
                  </span>
                </div>
              </button>
            )
          })}
        </div>
      </Panel>

      {/* Selected Session Detail */}
      {activeSession ? (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <div className="space-y-4 xl:col-span-7">
            <Panel>
              <PanelHeader
                title={
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="mono-num">{activeSession.id}</span>
                    <Badge tone="neutral">
                      {liveMetrics?.gpu_name ?? activeSession.gpu ?? '未知 GPU'}
                    </Badge>
                    <Badge tone={metricsSourceInfo.tone}>{metricsSourceInfo.label}</Badge>
                    {!isPilotOwned ? (
                      <Badge tone="warn">
                        <Lock className="h-3 w-3" />
                        只读 ({activeSession.ownership})
                      </Badge>
                    ) : null}
                  </div>
                }
                description={`Watchdog: ${activeSession.watchdog} · 费率来源：${RATE_SOURCE_LABEL[activeSession.rate.source]}${liveMetrics?.sampled_at ? ` · 采样时间：${formatDateTime(liveMetrics.sampled_at)} (${formatRelativeTime(liveMetrics.sampled_at)})` : ' · 采样时间：不可用'}`}
                action={
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={metricsQuery.isFetching}
                      onClick={() => void metricsQuery.refetch()}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      刷新监控
                    </Button>
                    {isPilotOwned ? (
                      <>
                        {activeSession.status === 'unclaimed' ? (
                          <Button
                            variant="primary"
                            size="sm"
                            loading={claimMutation.isPending}
                            onClick={() => claimMutation.mutate(activeSession.id)}
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            确认接管 (Claim)
                          </Button>
                        ) : null}
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={!canMutate}
                          loading={extendMutation.isPending}
                          onClick={() =>
                            extendMutation.mutate({ id: activeSession.id, minutes: 60 })
                          }
                        >
                          <Clock className="h-3.5 w-3.5" />
                          延长 60m
                        </Button>
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={!canMutate}
                          onClick={() => setStopTarget(activeSession)}
                        >
                          <Power className="h-3.5 w-3.5" />
                          停止实例
                        </Button>
                      </>
                    ) : null}
                  </div>
                }
              />
              <PanelBody className="space-y-4">
                {metricsExpired ? (
                  <div
                    role="status"
                    className="flex items-start gap-2 rounded-md border border-status-warn/30 bg-status-warn-bg px-3 py-2 text-xs text-status-warn"
                  >
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>
                      {metricsQuery.isError
                        ? '监控刷新失败，以下读数为历史快照（已过期，非实时值）。'
                        : `以下读数为历史快照（采样时间已超过 ${METRICS_STALE_SECONDS} 秒，非实时值）。`}
                    </span>
                  </div>
                ) : null}

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="text-text-secondary">GPU 使用率</span>
                      <span className="mono-num font-medium text-text-primary">
                        {liveMetrics?.gpu_percent != null
                          ? `${liveMetrics.gpu_percent}%`
                          : '不可用'}
                      </span>
                    </div>
                    <ProgressBar value={liveMetrics?.gpu_percent ?? 0} />
                  </div>
                  <div>
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="text-text-secondary">显存占用</span>
                      <span className="mono-num font-medium text-text-primary">
                        {vramUsedGb !== null && vramTotalGb !== null
                          ? `${formatNumber(vramUsedGb, 1)} / ${formatNumber(vramTotalGb, 1)} GB`
                          : '不可用'}
                      </span>
                    </div>
                    <ProgressBar
                      value={
                        vramUsedGb !== null && vramTotalGb
                          ? (vramUsedGb / vramTotalGb) * 100
                          : 0
                      }
                      tone="info"
                    />
                  </div>
                  <div>
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="text-text-secondary">CPU 使用率</span>
                      <span className="mono-num font-medium text-text-primary">
                        {liveMetrics?.cpu_percent != null
                          ? `${liveMetrics.cpu_percent}%`
                          : '不可用'}
                      </span>
                    </div>
                    <ProgressBar value={liveMetrics?.cpu_percent ?? 0} />
                  </div>
                  <div>
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="text-text-secondary">内存占用</span>
                      <span className="mono-num font-medium text-text-primary">
                        {liveMetrics?.memory_percent != null
                          ? `${liveMetrics.memory_percent}%`
                          : '不可用'}
                      </span>
                    </div>
                    <ProgressBar
                      value={liveMetrics?.memory_percent ?? 0}
                      tone="info"
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <div className="mb-1 flex justify-between text-xs">
                      <span className="text-text-secondary">磁盘占用</span>
                      <span className="mono-num font-medium text-text-primary">
                        {liveMetrics?.disk_percent != null
                          ? `${liveMetrics.disk_percent}%`
                          : '不可用'}
                      </span>
                    </div>
                    <ProgressBar value={liveMetrics?.disk_percent ?? 0} />
                  </div>
                </div>
              </PanelBody>
            </Panel>

            <LogViewer
              logs={logsPage?.items ?? []}
              title={`实例日志 · ${activeSession.id}`}
              maxHeightClass="max-h-64"
            />
          </div>

          <div className="space-y-4 xl:col-span-5">
            <Panel>
              <PanelHeader title="安全访问入口 (Access)" />
              <PanelBody className="space-y-3 text-xs">
                <div className="flex items-center justify-between rounded-md border border-border-subtle px-3 py-2.5">
                  <span className="flex items-center gap-2 text-text-secondary">
                    <Shield className="h-4 w-4 text-accent" />
                    访问模式
                  </span>
                  <Badge tone={activeSession.access === 'private_tunnel' ? 'active' : 'neutral'}>
                    {activeSession.access === 'private_tunnel'
                      ? 'Private Tunnel（私密隧道）'
                      : '不可用'}
                  </Badge>
                </div>
                <p className="text-text-tertiary leading-relaxed">
                  {activeSession.access === 'private_tunnel'
                    ? '本实例仅支持由管理员维护的私密隧道端口转发（Operator-managed forwarding），不暴露公共端口链接。'
                    : '当前实例未建立私密访问隧道或不属于 Colab Pilot 托管范围。'}
                </p>
                {isPilotOwned ? (
                  <Button asChild variant="secondary" size="sm">
                    <Link to="/deploy">
                      <Terminal className="h-3.5 w-3.5" />
                      前往应用部署页
                    </Link>
                  </Button>
                ) : null}
              </PanelBody>
            </Panel>
          </div>
        </div>
      ) : null}

      <ConfirmDialog
        open={Boolean(stopTarget)}
        onOpenChange={(open) => {
          if (!open) setStopTarget(null)
        }}
        title={`停止实例 ${stopTarget?.id ?? ''}`}
        description="停止操作将进入 releasing 状态，直至后端确认远端 Colab 运行时彻底释放。"
        warningNote="警告：实例本地磁盘（/content）中未保存至 Google Drive 或外部存储的临时数据可能永久丢失。"
        confirmLabel="确认停止实例"
        destructive
        loading={stopMutation.isPending}
        onConfirm={() => {
          if (stopTarget) stopMutation.mutate(stopTarget.id)
        }}
      />
    </div>
  )
}
