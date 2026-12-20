import { useQuery } from '@tanstack/react-query'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Clock,
  Cpu,
  Gauge,
  Rocket,
  Server,
  Zap,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api, queryKeys } from '@/api/endpoints'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { MetricCard } from '@/components/ui/MetricCard'
import { ProgressBar } from '@/components/ui/Progress'
import {
  EmptyState,
  ErrorState,
  PageLoadingSkeleton,
  StaleDataBanner,
} from '@/components/ui/StateViews'
import {
  formatCu,
  formatCuRate,
  formatDateTime,
  formatDurationSeconds,
  formatNumber,
} from '@/lib/utils'
import type { RateSource, TaskState } from '@/types/api'

const TASK_STATE_BADGE: Record<
  TaskState,
  { label: string; tone: 'active' | 'warn' | 'danger' | 'neutral' }
> = {
  queued: { label: '排队中', tone: 'active' },
  requesting: { label: '正在申请', tone: 'active' },
  waiting: { label: '退避等待中', tone: 'active' },
  paused: { label: '已暂停', tone: 'warn' },
  reconciling: { label: '状态对账中', tone: 'warn' },
  succeeded: { label: '已分配', tone: 'active' },
  failed: { label: '申请失败', tone: 'danger' },
  timed_out: { label: '等待超时', tone: 'warn' },
  cancelled: { label: '已取消', tone: 'neutral' },
}

const RATE_SOURCE_LABEL: Record<RateSource, string> = {
  estimated: '估算费率',
  measured: '实测费率',
  provider_reported: '平台回报',
  unavailable: '费率未知',
}

export function DashboardPage() {
  const {
    data: dashboard,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: queryKeys.dashboard,
    queryFn: () => api.getDashboard(),
    refetchInterval: 15_000,
  })

  const { data: sessionsPage } = useQuery({
    queryKey: queryKeys.sessions,
    queryFn: () => api.getSessions(),
  })

  const { data: dayAnalytics } = useQuery({
    queryKey: queryKeys.analytics('day'),
    queryFn: () => api.getAnalytics({ group_by: 'day', limit: 14 }),
  })

  const { data: recentHistory } = useQuery({
    queryKey: queryKeys.history({ limit: 6, offset: 0 }),
    queryFn: () => api.getHistory({ limit: 6, offset: 0 }),
  })

  if (isLoading) return <PageLoadingSkeleton cards={4} />
  if (isError || !dashboard) {
    return (
      <ErrorState
        message={error instanceof Error ? error.message : undefined}
        onRetry={() => void refetch()}
      />
    )
  }

  const { health, account, task, session } = dashboard
  const activeSessions = (sessionsPage?.items ?? []).filter(
    (s) => s.status === 'active' || s.status === 'unclaimed' || s.status === 'verifying',
  )
  const primarySession = session ?? activeSessions[0] ?? null

  const balanceCu = account?.balance_cu ?? null
  const currentRate =
    account?.rate.cu_per_hour ?? primarySession?.rate.cu_per_hour ?? null
  const rateSource =
    account?.rate.source !== 'unavailable'
      ? account?.rate.source ?? 'unavailable'
      : primarySession?.rate.source ?? 'unavailable'

  const estimatedHours =
    balanceCu !== null && currentRate !== null && currentRate > 0
      ? balanceCu / currentRate
      : null

  const taskBadge = task
    ? TASK_STATE_BADGE[task.status]
    : { label: '空闲待命', tone: 'neutral' as const }

  const vramTotalGb =
    primarySession?.metrics.vram_total_mib != null
      ? primarySession.metrics.vram_total_mib / 1024
      : null
  const vramUsedGb =
    primarySession?.metrics.vram_used_mib != null
      ? primarySession.metrics.vram_used_mib / 1024
      : null

  const chartData = (dayAnalytics?.items ?? []).map((b) => ({
    label: b.key.slice(5),
    cu: b.measured_cu ?? b.estimated_cu,
  }))

  return (
    <div className="space-y-4">
      <StaleDataBanner
        updatedAt={account?.sampled_at ?? primarySession?.metrics.sampled_at}
        onRefresh={() => void refetch()}
        isFetching={isFetching}
      />

      {/* Provider Mode Warning (per docs/frontend-integration.md) */}
      {health.provider !== 'colab' ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-status-warn/30 bg-status-warn-bg px-3.5 py-2 text-xs text-status-warn">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>
              当前后端 Provider 模式为 <strong className="font-mono uppercase">{health.provider}</strong>
              （版本 {health.version}），此模式下不会分配真实 Google Colab GPU 资源。
            </span>
          </div>
          <Link to="/settings" className="underline hover:opacity-80">
            查看系统状态
          </Link>
        </div>
      ) : null}

      {/* Quick Action Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border-subtle bg-bg-surface px-4 py-3">
        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          <span className="text-text-tertiary">调度状态</span>
          <Badge
            tone={taskBadge.tone}
            dot
            pulse={task?.status === 'requesting' || task?.status === 'waiting'}
          >
            {taskBadge.label}
          </Badge>
          {primarySession ? (
            <>
              <span className="hidden text-border-strong sm:inline">|</span>
              <span className="text-text-secondary">
                当前实例{' '}
                <strong className="font-medium text-text-primary">
                  {primarySession.metrics.gpu_name ?? primarySession.gpu ?? '未知 GPU'}
                </strong>
              </span>
              {vramTotalGb !== null ? (
                <span className="mono-num text-text-tertiary">
                  显存 {vramUsedGb !== null ? formatNumber(vramUsedGb, 1) : '--'} /{' '}
                  {formatNumber(vramTotalGb, 1)} GB
                </span>
              ) : null}
            </>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <Button asChild variant="primary" size="md">
            <Link to="/scheduler">
              <Cpu className="h-3.5 w-3.5" />
              快速申请 GPU
            </Link>
          </Button>
          <Button asChild variant="secondary" size="md">
            <Link to="/deploy">
              <Rocket className="h-3.5 w-3.5" />
              快速部署应用
            </Link>
          </Button>
        </div>
      </div>

      {/* Primary KPI Grid */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <MetricCard
          accent
          label="剩余 CU"
          value={balanceCu !== null ? formatNumber(balanceCu, 2) : '不可用'}
          icon={<Zap className="h-4 w-4 text-accent" />}
          subtext={
            account
              ? `账号 ${account.email ?? account.id}`
              : '尚未连接 Google 账号'
          }
        />
        <MetricCard
          label="当前 CU/h"
          value={currentRate !== null ? formatCuRate(currentRate) : '不可用'}
          icon={<Activity className="h-4 w-4" />}
          subtext={`来源：${RATE_SOURCE_LABEL[rateSource]}`}
        />
        <MetricCard
          label="预计剩余时间"
          value={estimatedHours !== null ? `${formatNumber(estimatedHours, 1)} h` : '--'}
          icon={<Clock className="h-4 w-4" />}
          subtext="按账号当前总消耗速率估算"
        />
        <MetricCard
          label="运行实例数量"
          value={activeSessions.length}
          icon={<Server className="h-4 w-4" />}
          subtext={
            <Link
              to="/sessions"
              className="inline-flex items-center gap-1 text-accent hover:underline"
            >
              管理运行实例
              <ArrowRight className="h-3 w-3" />
            </Link>
          }
        />
      </div>

      {/* Middle Row: CU Trend + Active GPU Status */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Panel className="lg:col-span-2">
          <PanelHeader
            title="近期算力消费曲线"
            description="基于 /api/v1/analytics?group_by=day 聚合（未知消费不按 0 累加）"
            action={
              <Link to="/analytics" className="text-xs text-accent hover:underline">
                完整分析
              </Link>
            }
          />
          <PanelBody className="pt-3">
            {chartData.length === 0 ? (
              <EmptyState
                title="暂无算力消费采样"
                description="产生运行实例并完成计费采样后，此处将展示消费趋势。"
              />
            ) : (
              <div className="h-60 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart
                    data={chartData}
                    margin={{ top: 8, right: 12, left: -12, bottom: 0 }}
                  >
                    <CartesianGrid
                      stroke="var(--border-subtle)"
                      strokeDasharray="3 3"
                      vertical={false}
                    />
                    <XAxis
                      dataKey="label"
                      tick={{ fill: 'var(--text-tertiary)', fontSize: 11 }}
                      axisLine={{ stroke: 'var(--border-subtle)' }}
                      tickLine={false}
                    />
                    <YAxis
                      tick={{ fill: 'var(--text-tertiary)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      unit=" CU"
                      width={56}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--bg-elevated)',
                        borderColor: 'var(--border-default)',
                        borderRadius: '6px',
                        fontSize: '12px',
                        color: 'var(--text-primary)',
                      }}
                      formatter={(value) => [
                        value !== null ? `${Number(value).toFixed(2)} CU` : '不可用',
                        '日消费',
                      ]}
                    />
                    <Line
                      type="monotone"
                      dataKey="cu"
                      stroke="var(--accent)"
                      strokeWidth={2}
                      dot={{ r: 2.5, fill: 'var(--accent)' }}
                      connectNulls={false}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </PanelBody>
        </Panel>

        <Panel>
          <PanelHeader
            title="当前 GPU 状态"
            description={
              primarySession
                ? `来源：${primarySession.metrics.source ?? (health.provider === 'mock' ? 'legacy mock' : 'unavailable')}${primarySession.metrics.sampled_at ? ` · ${formatDateTime(primarySession.metrics.sampled_at)}` : ''}`
                : '主运行实例硬件快照'
            }
            action={
              <Link to="/sessions" className="text-xs text-accent hover:underline">
                详情
              </Link>
            }
          />
          <PanelBody>
            {primarySession ? (
              <div className="space-y-4">
                <div className="flex items-center justify-between rounded-md border border-border-subtle bg-bg-subtle/60 px-3 py-2.5">
                  <div>
                    <div className="text-sm font-semibold text-text-primary">
                      {primarySession.metrics.gpu_name ?? primarySession.gpu ?? '未知型号'}
                    </div>
                    <div className="mono-num mt-0.5 text-xs text-text-tertiary">
                      {vramTotalGb !== null
                        ? `${formatNumber(vramTotalGb, 1)} GB VRAM`
                        : '显存信息不可用'}
                    </div>
                  </div>
                  <Badge tone={primarySession.status === 'active' ? 'active' : 'warn'} dot>
                    {primarySession.status}
                  </Badge>
                </div>

                <div className="space-y-3">
                  <div>
                    <div className="mb-1.5 flex items-center justify-between text-xs">
                      <span className="flex items-center gap-1.5 text-text-secondary">
                        <Gauge className="h-3.5 w-3.5 text-text-tertiary" />
                        GPU 利用率
                      </span>
                      <span className="mono-num font-medium text-text-primary">
                        {primarySession.metrics.gpu_percent !== null
                          ? `${primarySession.metrics.gpu_percent}%`
                          : '不可用'}
                      </span>
                    </div>
                    <ProgressBar value={primarySession.metrics.gpu_percent ?? 0} />
                  </div>

                  <div>
                    <div className="mb-1.5 flex items-center justify-between text-xs">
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
                </div>
              </div>
            ) : (
              <EmptyState
                title="暂无运行中的 GPU"
                description="前往 GPU 调度页面申请新实例，或从部署模板启动。"
                action={
                  <Button asChild variant="primary" size="sm">
                    <Link to="/scheduler">立即申请</Link>
                  </Button>
                }
              />
            )}
          </PanelBody>
        </Panel>
      </div>

      {/* Recent History */}
      <Panel>
        <PanelHeader
          title="最近运行记录"
          description="最近 6 条调度与实例运行汇总"
          action={
            <Link
              to="/history"
              className="inline-flex items-center gap-1 text-xs text-accent hover:underline"
            >
              查看全部
              <ArrowRight className="h-3 w-3" />
            </Link>
          }
        />
        {(recentHistory?.items ?? []).length === 0 ? (
          <PanelBody>
            <EmptyState
              title="暂无历史记录"
              description="完成 GPU 调度或实例运行后，记录会自动汇总在此。"
            />
          </PanelBody>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border-subtle bg-bg-subtle/50 text-[11px] text-text-tertiary">
                <tr>
                  <th className="px-4 py-2.5 font-medium">任务 / 实例 ID</th>
                  <th className="px-4 py-2.5 font-medium">GPU</th>
                  <th className="px-4 py-2.5 font-medium">状态</th>
                  <th className="px-4 py-2.5 font-medium text-right">等待时长</th>
                  <th className="px-4 py-2.5 font-medium text-right">实测消费</th>
                  <th className="px-4 py-2.5 font-medium text-right">创建时间</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {(recentHistory?.items ?? []).map((item, idx) => {
                  const id = item.session?.id ?? item.task?.id ?? `row-${idx}`
                  const gpu = item.session?.gpu ?? item.task?.current_gpu ?? '--'
                  const status = item.task?.status ?? item.session?.status ?? 'unknown'
                  const createdAt = item.task?.created_at ?? item.session?.started_at
                  return (
                    <tr key={id} className="hover:bg-bg-subtle/40 transition-colors">
                      <td className="mono-num px-4 py-2.5 font-medium text-text-primary">
                        {id}
                      </td>
                      <td className="px-4 py-2.5 text-text-secondary">{gpu}</td>
                      <td className="px-4 py-2.5">
                        <Badge
                          tone={
                            status === 'succeeded' || status === 'released'
                              ? 'active'
                              : status === 'timed_out'
                                ? 'warn'
                                : status === 'failed'
                                  ? 'danger'
                                  : 'neutral'
                          }
                        >
                          {status}
                        </Badge>
                      </td>
                      <td className="mono-num px-4 py-2.5 text-right text-text-secondary">
                        {item.wait_seconds !== null
                          ? formatDurationSeconds(item.wait_seconds)
                          : '--'}
                      </td>
                      <td className="mono-num px-4 py-2.5 text-right text-text-primary">
                        {item.measured_cu !== null ? formatCu(item.measured_cu) : '不可用'}
                      </td>
                      <td className="mono-num px-4 py-2.5 text-right text-text-tertiary">
                        {createdAt ? formatDateTime(createdAt) : '--'}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  )
}
