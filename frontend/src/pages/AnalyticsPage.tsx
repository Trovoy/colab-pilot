import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import { BarChart3, Clock, Cpu, TrendingUp } from 'lucide-react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api, queryKeys } from '@/api/endpoints'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { SelectField } from '@/components/ui/Input'
import { MetricCard } from '@/components/ui/MetricCard'
import { ProgressBar } from '@/components/ui/Progress'
import { ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import { formatCu, formatDurationSeconds, formatNumber } from '@/lib/utils'
import type { Bucket, Gpu } from '@/types/api'

const MIN_NORMAL_SAMPLES = 5
const FALLBACK_HEATMAP_TIMEZONE = 'Asia/Taipei'

function getBrowserTimezone(): string {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone
    if (tz && tz.length <= 64 && !tz.startsWith('/') && !tz.includes('..')) {
      return tz
    }
  } catch {
    // Ignore Intl errors and fall back
  }
  return FALLBACK_HEATMAP_TIMEZONE
}
const HEATMAP_GPUS: Gpu[] = ['T4', 'L4', 'G4', 'A100', 'H100']
const ISO_WEEKDAYS: Array<{ iso: number; label: string }> = [
  { iso: 1, label: '周一' },
  { iso: 2, label: '周二' },
  { iso: 3, label: '周三' },
  { iso: 4, label: '周四' },
  { iso: 5, label: '周五' },
  { iso: 6, label: '周六' },
  { iso: 7, label: '周日' },
]
const HOURS = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0'))

function formatHeatPercent(ratio: number): string {
  if (ratio <= 0) return '0%'
  if (ratio >= 1) return '100%'
  const rounded = Math.round(ratio * 100)
  if (rounded <= 0) return '<1%'
  if (rounded >= 100) return '>99%'
  return `${rounded}%`
}

function getHeatCellStyle(bucket: Bucket | undefined): React.CSSProperties | undefined {
  if (!bucket || bucket.requests <= 0 || bucket.success_ratio === null) {
    return undefined
  }
  const r = bucket.success_ratio
  if (r <= 0) {
    return { backgroundColor: 'var(--heat-0-bg)', color: 'var(--heat-0-fg)' }
  }
  if (r >= 1) {
    return { backgroundColor: 'var(--heat-100-bg)', color: 'var(--heat-100-fg)' }
  }
  const pct = r * 100
  if (pct < 40) {
    return { backgroundColor: 'var(--heat-low-bg)', color: 'var(--heat-low-fg)' }
  }
  if (pct < 70) {
    return { backgroundColor: 'var(--heat-mid-bg)', color: 'var(--heat-mid-fg)' }
  }
  return { backgroundColor: 'var(--heat-high-bg)', color: 'var(--heat-high-fg)' }
}

export function AnalyticsPage() {
  const heatmapTimezone = React.useMemo(() => getBrowserTimezone(), [])
  const [heatmapGpu, setHeatmapGpu] = React.useState<Gpu | 'ALL'>('ALL')
  const [hoveredCell, setHoveredCell] = React.useState<{
    dayLabel: string
    hour: string
    bucket: Bucket | undefined
  } | null>(null)

  const gpuQuery = useQuery({
    queryKey: queryKeys.analytics('gpu'),
    queryFn: () => api.getAnalytics({ group_by: 'gpu' }),
  })
  const dayQuery = useQuery({
    queryKey: queryKeys.analytics('day'),
    queryFn: () => api.getAnalytics({ group_by: 'day', limit: 30 }),
  })
  const monthQuery = useQuery({
    queryKey: queryKeys.analytics('month'),
    queryFn: () => api.getAnalytics({ group_by: 'month', limit: 12 }),
  })
  const selectedGpuParam = heatmapGpu === 'ALL' ? undefined : heatmapGpu
  const weekdayHourQuery = useQuery({
    queryKey: queryKeys.analytics('weekday_hour', undefined, undefined, {
      metric: 'attempts',
      timezone: heatmapTimezone,
      gpu: selectedGpuParam,
    }),
    queryFn: () =>
      api.getAnalytics({
        group_by: 'weekday_hour',
        limit: 168,
        metric: 'attempts',
        timezone: heatmapTimezone,
        gpu: selectedGpuParam,
      }),
  })

  if (
    gpuQuery.isLoading ||
    dayQuery.isLoading ||
    monthQuery.isLoading ||
    weekdayHourQuery.isLoading
  ) {
    return <PageLoadingSkeleton cards={4} />
  }
  if (gpuQuery.isError || !gpuQuery.data) {
    return <ErrorState onRetry={() => void gpuQuery.refetch()} />
  }

  const gpuBuckets = gpuQuery.data.items
  const dayBuckets = dayQuery.data?.items ?? []
  const monthBuckets = monthQuery.data?.items ?? []
  const weekdayHourBuckets = weekdayHourQuery.data?.items ?? []

  // Per docs/frontend-integration.md: NEVER sum unknown (null) costs as zero
  const knownCuBuckets = gpuBuckets.filter((b) => b.measured_cu !== null)
  const totalMeasuredCu =
    knownCuBuckets.length > 0
      ? knownCuBuckets.reduce((acc, b) => acc + (b.measured_cu ?? 0), 0)
      : null
  const hasUnknownCosts = gpuBuckets.some((b) => b.measured_cu === null)

  const totalRuntimeHours =
    gpuBuckets.reduce((acc, b) => acc + (b.runtime_seconds ?? 0), 0) / 3600
  const totalRequests = gpuBuckets.reduce((acc, b) => acc + b.requests, 0)
  const totalSuccesses = gpuBuckets.reduce((acc, b) => acc + b.successes, 0)
  const overallSuccessRate =
    totalRequests > 0 ? (totalSuccesses / totalRequests) * 100 : null

  const waitBuckets = gpuBuckets.filter(
    (b) => b.average_wait_seconds !== null && b.successes > 0,
  )
  const weightedAvgWait =
    waitBuckets.length > 0
      ? waitBuckets.reduce(
          (acc, b) => acc + (b.average_wait_seconds ?? 0) * b.successes,
          0,
        ) / waitBuckets.reduce((acc, b) => acc + b.successes, 0)
      : null

  const cellMap = new Map(weekdayHourBuckets.map((b) => [b.key, b]))

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <MetricCard
          accent
          label="已知实测消费"
          value={totalMeasuredCu !== null ? formatCu(totalMeasuredCu) : '不可用'}
          icon={<TrendingUp className="h-4 w-4 text-accent" />}
          subtext={hasUnknownCosts ? '部分型号缺少实测费率，未按 0 计入' : '全部 GPU 实测汇总'}
        />
        <MetricCard
          label="累计运行时长"
          value={`${formatNumber(totalRuntimeHours, 1)} h`}
          icon={<Clock className="h-4 w-4" />}
          subtext="按实际分配硬件统计"
        />
        <MetricCard
          label="综合申请成功率"
          value={overallSuccessRate !== null ? `${formatNumber(overallSuccessRate, 1)}%` : '--'}
          icon={<Cpu className="h-4 w-4" />}
          subtext={`成功 ${totalSuccesses} / 有效请求 ${totalRequests}`}
        />
        <MetricCard
          label="平均等待时间"
          value={weightedAvgWait !== null ? formatDurationSeconds(weightedAvgWait) : '--'}
          icon={<BarChart3 className="h-4 w-4" />}
          subtext="仅统计成功分配任务"
        />
      </div>

      {/* Daily & Monthly Charts */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel>
          <PanelHeader title="每日 CU 消费趋势 (UTC)" description="group_by=day" />
          <PanelBody>
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart
                  data={dayBuckets.map((b) => ({
                    label: b.key.slice(5),
                    cu: b.measured_cu,
                  }))}
                  margin={{ top: 8, right: 12, left: -14, bottom: 0 }}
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
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: 'var(--bg-elevated)',
                      borderColor: 'var(--border-default)',
                      borderRadius: '6px',
                      fontSize: '12px',
                    }}
                    formatter={(v) => [
                      v !== null ? `${Number(v).toFixed(2)} CU` : '不可用',
                      '实测消费',
                    ]}
                  />
                  <Line
                    type="monotone"
                    dataKey="cu"
                    stroke="var(--accent)"
                    strokeWidth={2}
                    dot={{ r: 2.5, fill: 'var(--accent)' }}
                    isAnimationActive={false}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </PanelBody>
        </Panel>

        <Panel>
          <PanelHeader title="每月 CU 消费统计 (UTC)" description="group_by=month" />
          <PanelBody>
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={monthBuckets.map((b) => ({
                    month: b.key,
                    cu: b.measured_cu ?? 0,
                  }))}
                  margin={{ top: 8, right: 12, left: -14, bottom: 0 }}
                >
                  <CartesianGrid
                    stroke="var(--border-subtle)"
                    strokeDasharray="3 3"
                    vertical={false}
                  />
                  <XAxis
                    dataKey="month"
                    tick={{ fill: 'var(--text-tertiary)', fontSize: 11 }}
                    axisLine={{ stroke: 'var(--border-subtle)' }}
                    tickLine={false}
                  />
                  <YAxis
                    tick={{ fill: 'var(--text-tertiary)', fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: 'var(--bg-elevated)',
                      borderColor: 'var(--border-default)',
                      borderRadius: '6px',
                      fontSize: '12px',
                    }}
                    formatter={(v) => [`${Number(v).toFixed(1)} CU`, '月消费']}
                  />
                  <Bar
                    dataKey="cu"
                    fill="var(--accent)"
                    radius={[3, 3, 0, 0]}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </PanelBody>
        </Panel>
      </div>

      {/* GPU Breakdown Table */}
      <Panel>
        <PanelHeader
          title="各 GPU 型号消费占比与调度表现"
          description="group_by=gpu · 未知消费标注为「不可用」"
        />
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-border-subtle bg-bg-subtle/50 text-[11px] text-text-tertiary">
              <tr>
                <th className="px-4 py-2.5 font-medium">GPU</th>
                <th className="px-4 py-2.5 font-medium">消费占比</th>
                <th className="px-4 py-2.5 font-medium text-right">实测消费</th>
                <th className="px-4 py-2.5 font-medium text-right">申请成功率</th>
                <th className="px-4 py-2.5 font-medium text-right">平均等待</th>
                <th className="px-4 py-2.5 font-medium text-right">运行时长</th>
                <th className="px-4 py-2.5 font-medium text-right">样本数</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-subtle">
              {gpuBuckets.map((row) => {
                const share =
                  totalMeasuredCu && row.measured_cu !== null
                    ? (row.measured_cu / totalMeasuredCu) * 100
                    : null
                return (
                  <tr key={row.key} className="hover:bg-bg-subtle/40">
                    <td className="px-4 py-2.5 font-medium text-text-primary">
                      NVIDIA {row.key}
                    </td>
                    <td className="px-4 py-2.5 w-44">
                      {share !== null ? (
                        <div className="flex items-center gap-2">
                          <ProgressBar value={share} className="w-24" />
                          <span className="mono-num text-text-secondary">
                            {formatNumber(share, 1)}%
                          </span>
                        </div>
                      ) : (
                        <span className="text-text-tertiary">不可用</span>
                      )}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-text-primary">
                      {row.measured_cu !== null ? formatCu(row.measured_cu) : '不可用'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-accent">
                      {row.success_ratio !== null
                        ? `${formatNumber(row.success_ratio * 100, 1)}%`
                        : '--'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-text-secondary">
                      {row.average_wait_seconds !== null
                        ? formatDurationSeconds(row.average_wait_seconds)
                        : '--'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-text-secondary">
                      {row.runtime_seconds !== null
                        ? `${formatNumber(row.runtime_seconds / 3600, 1)} h`
                        : '不可用'}
                    </td>
                    <td className="mono-num px-4 py-2.5 text-right text-text-tertiary">
                      {row.requests}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Panel>

      {/* 7x24 Local Timezone Attempts Success Rate Heatmap */}
      <Panel>
        <PanelHeader
          title={`7×24 小时申请成功率热力图（${heatmapTimezone}）`}
          description="按单次尝试统计成功与资源不足，排除网络、限流、授权等异常；0 次显示斜纹，1–4 次虚线框角标提示样本少（文字不淡化），≥5 次正常"
          action={
            <div className="flex flex-wrap items-center gap-3">
              <div className="w-32">
                <SelectField
                  aria-label="热力图 GPU 筛选"
                  value={heatmapGpu}
                  onChange={(e) => {
                    setHeatmapGpu(e.target.value as Gpu | 'ALL')
                    setHoveredCell(null)
                  }}
                >
                  <option value="ALL">全部 GPU</option>
                  {HEATMAP_GPUS.map((g) => (
                    <option key={g} value={g}>
                      NVIDIA {g}
                    </option>
                  ))}
                </SelectField>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-text-tertiary">
                <span className="inline-flex items-center gap-1">
                  <span className="heat-insufficient-cell inline-block h-3 w-3 rounded-[2px] border border-border-default" />
                  无样本 (0)
                </span>
                <span className="inline-flex items-center gap-1">
                  <span
                    className="inline-block h-3 w-3 rounded-[2px]"
                    style={{ backgroundColor: 'var(--heat-0-bg)' }}
                  />
                  0%
                </span>
                <span className="inline-flex items-center gap-1">
                  <span
                    className="inline-block h-3 w-3 rounded-[2px]"
                    style={{ backgroundColor: 'var(--heat-low-bg)' }}
                  />
                  1–39%
                </span>
                <span className="inline-flex items-center gap-1">
                  <span
                    className="inline-block h-3 w-3 rounded-[2px]"
                    style={{ backgroundColor: 'var(--heat-mid-bg)' }}
                  />
                  40–69%
                </span>
                <span className="inline-flex items-center gap-1">
                  <span
                    className="inline-block h-3 w-3 rounded-[2px]"
                    style={{ backgroundColor: 'var(--heat-high-bg)' }}
                  />
                  70–99%
                </span>
                <span className="inline-flex items-center gap-1">
                  <span
                    className="inline-block h-3 w-3 rounded-[2px]"
                    style={{ backgroundColor: 'var(--heat-100-bg)' }}
                  />
                  100%
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="relative inline-block h-3 w-3 rounded-[2px] border border-dashed border-text-secondary/70 bg-bg-subtle">
                    <span className="absolute right-0.5 top-0.5 h-1 w-1 rounded-full bg-text-secondary" />
                  </span>
                  样本少 (1–4)
                </span>
              </div>
            </div>
          }
        />
        <PanelBody>
          <div className="overflow-x-auto pb-2">
            <div className="min-w-[880px]">
              <div className="mb-1.5 grid grid-cols-[44px_repeat(24,minmax(0,1fr))] gap-1 text-center text-[10px] text-text-tertiary mono-num">
                <div />
                {HOURS.map((h) => (
                  <div key={h}>{h}</div>
                ))}
              </div>

              <div className="space-y-1">
                {ISO_WEEKDAYS.map((day) => (
                  <div
                    key={day.iso}
                    className="grid grid-cols-[44px_repeat(24,minmax(0,1fr))] items-center gap-1"
                  >
                    <span className="text-[11px] text-text-secondary">{day.label}</span>
                    {HOURS.map((hour) => {
                      const key = `${day.iso}-${hour}`
                      const bucket = cellMap.get(key)
                      const noSamples =
                        !bucket || bucket.requests <= 0 || bucket.success_ratio === null
                      const lowSample =
                        !noSamples && bucket.requests < MIN_NORMAL_SAMPLES
                      const pctLabel = noSamples
                        ? ''
                        : formatHeatPercent(bucket.success_ratio!)
                      return (
                        <button
                          key={key}
                          type="button"
                          onMouseEnter={() =>
                            setHoveredCell({ dayLabel: day.label, hour, bucket })
                          }
                          onFocus={() =>
                            setHoveredCell({ dayLabel: day.label, hour, bucket })
                          }
                          aria-label={
                            noSamples
                              ? `${day.label} ${heatmapTimezone} ${hour}:00 无样本`
                              : lowSample
                                ? `${day.label} ${heatmapTimezone} ${hour}:00 成功率 ${pctLabel}（样本少，仅 ${bucket.requests} 次）`
                                : `${day.label} ${heatmapTimezone} ${hour}:00 成功率 ${pctLabel}（${bucket.requests} 次）`
                          }
                          className={`relative flex h-7 w-full items-center justify-center rounded-[3px] border text-[10px] font-medium mono-num leading-none transition-transform hover:scale-105 hover:border-text-primary/60 cursor-pointer ${
                            noSamples
                              ? 'heat-insufficient-cell border-border-subtle'
                              : lowSample
                                ? 'border-dashed border-text-primary/45'
                                : 'border-transparent'
                          }`}
                          style={getHeatCellStyle(bucket)}
                        >
                          {!noSamples ? (
                            <>
                              <span>{pctLabel}</span>
                              {lowSample ? (
                                <span
                                  aria-hidden="true"
                                  className="absolute right-0.5 top-0.5 h-1 w-1 rounded-full bg-current opacity-80"
                                />
                              ) : null}
                            </>
                          ) : null}
                        </button>
                      )
                    })}
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-subtle bg-bg-subtle/40 px-3 py-2 text-xs">
            {hoveredCell ? (
              <>
                <span className="font-medium text-text-primary">
                  {hoveredCell.dayLabel}{' '}
                  <span className="mono-num">
                    {heatmapTimezone} {hoveredCell.hour}:00 - {hoveredCell.hour}:59
                  </span>
                  {heatmapGpu !== 'ALL' ? (
                    <span className="ml-1.5 text-text-tertiary">· NVIDIA {heatmapGpu}</span>
                  ) : null}
                </span>
                <span className="mono-num text-text-secondary">
                  {!hoveredCell.bucket ||
                  hoveredCell.bucket.requests <= 0 ||
                  hoveredCell.bucket.success_ratio === null
                    ? '无样本（0 次有效尝试）'
                    : hoveredCell.bucket.requests < MIN_NORMAL_SAMPLES
                      ? `成功率 ${formatHeatPercent(hoveredCell.bucket.success_ratio)}（样本少：仅 ${hoveredCell.bucket.requests} 次尝试，成功 ${hoveredCell.bucket.successes} 次）`
                      : `成功率 ${formatHeatPercent(hoveredCell.bucket.success_ratio)} · 尝试 ${hoveredCell.bucket.requests} 次（成功 ${hoveredCell.bucket.successes} 次）`}
                </span>
              </>
            ) : (
              <span className="text-text-tertiary">
                悬停或点击任意时间格子查看按次尝试成功率与样本数（1-00 表示 {heatmapTimezone} 周一 00:00）
              </span>
            )}
          </div>
        </PanelBody>
      </Panel>
    </div>
  )
}
