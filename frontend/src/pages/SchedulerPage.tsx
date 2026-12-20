import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronLeft,
  ChevronRight,
  GripVertical,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  Square,
  Timer,
} from 'lucide-react'
import { toast } from 'sonner'
import { generateIdempotencyKey } from '@/api/client'
import { api, queryKeys } from '@/api/endpoints'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { Input, Label, SelectField } from '@/components/ui/Input'
import { LogViewer } from '@/components/ui/LogViewer'
import { ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import {
  cn,
  formatCountdown,
  formatCu,
  formatCuRate,
  formatDateTime,
  formatDurationSeconds,
  formatNumber,
} from '@/lib/utils'
import { useDraftStore } from '@/stores/draftStore'
import type { Gpu, Hardware, Preflight, RateSource } from '@/types/api'

const RATE_SOURCE_LABEL: Record<RateSource, string> = {
  estimated: '估算',
  measured: '实测',
  provider_reported: '平台',
  unavailable: '未知',
}

export function SchedulerPage() {
  const queryClient = useQueryClient()
  const draft = useDraftStore((s) => s.schedulerDraft)
  const lastSubmitted = useDraftStore((s) => s.lastSubmittedScheduler)
  const updateDraft = useDraftStore((s) => s.updateSchedulerDraft)
  const updatePolicy = useDraftStore((s) => s.updateSchedulerPolicy)
  const setDraft = useDraftStore((s) => s.setSchedulerDraft)
  const recordLastSubmitted = useDraftStore((s) => s.recordLastSubmittedScheduler)

  const [draggedGpu, setDraggedGpu] = React.useState<Gpu | null>(null)
  const [cancelConfirmOpen, setCancelConfirmOpen] = React.useState(false)
  const [preflightResult, setPreflightResult] = React.useState<Preflight | null>(null)
  const [attemptsPageIdx, setAttemptsPageIdx] = React.useState(0)
  const attemptsLimit = 10
  const [nowMs, setNowMs] = React.useState(() => Date.now())

  React.useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])

  const { data: accountsPage } = useQuery({
    queryKey: queryKeys.accounts,
    queryFn: () => api.getAccounts(),
  })

  const activeAccountId =
    draft.accountId && accountsPage?.items.some((a) => a.id === draft.accountId)
      ? draft.accountId
      : (accountsPage?.items[0]?.id ?? '')

  const {
    data: gpusPage,
    isLoading: gpusLoading,
    isError: gpusError,
    refetch: refetchGpus,
  } = useQuery({
    queryKey: queryKeys.gpus(activeAccountId || undefined),
    queryFn: () => api.getGpus(activeAccountId || undefined),
  })

  const { data: gpuAnalytics } = useQuery({
    queryKey: queryKeys.analytics('gpu'),
    queryFn: () => api.getAnalytics({ group_by: 'gpu' }),
  })

  const { data: tasksPage } = useQuery({
    queryKey: queryKeys.tasks,
    queryFn: () => api.getTasks(10, 0),
    refetchInterval: 4000,
  })

  const { data: templatesPage } = useQuery({
    queryKey: queryKeys.templates,
    queryFn: () => api.getTemplates(),
  })

  const activeTask = React.useMemo(() => {
    const list = tasksPage?.items ?? []
    return (
      list.find((t) =>
        ['queued', 'requesting', 'waiting', 'paused', 'reconciling'].includes(t.status),
      ) ??
      list[0] ??
      null
    )
  }, [tasksPage])

  const { data: taskLogsPage } = useQuery({
    queryKey: queryKeys.taskLogs(activeTask?.id ?? 'none'),
    queryFn: () => api.getTaskLogs(activeTask!.id),
    enabled: Boolean(activeTask?.id),
    refetchInterval: 4000,
  })

  const { data: attemptsPage } = useQuery({
    queryKey: queryKeys.taskAttempts(
      activeTask?.id ?? 'none',
      attemptsLimit,
      attemptsPageIdx * attemptsLimit,
    ),
    queryFn: () =>
      api.getTaskAttempts(
        activeTask!.id,
        attemptsLimit,
        attemptsPageIdx * attemptsLimit,
      ),
    enabled: Boolean(activeTask?.id),
    refetchInterval: 4000,
  })

  const preflightMutation = useMutation({
    mutationFn: () => {
      if (!activeAccountId) throw new Error('请先选择或授权 Google 账号')
      return api.preflightScheduler(
        {
          account_id: activeAccountId,
          policy: draft.policy,
          template_id: draft.templateId,
        },
        generateIdempotencyKey(),
      )
    },
    onSuccess: (res) => {
      setPreflightResult(res)
      if (res.allowed) {
        toast.success('预检通过（非绑定评估，未触发申请）')
      } else {
        toast.warning(`预检未通过：${res.blockers.join(', ') || '候选 GPU 被阻断'}`)
      }
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '预检请求失败'),
  })

  const startMutation = useMutation({
    mutationFn: () => {
      if (!activeAccountId) throw new Error('请先在账号管理页面完成 Google OAuth 授权')
      return api.createTask(
        {
          account_id: activeAccountId,
          policy: draft.policy,
          template_id: draft.templateId,
        },
        generateIdempotencyKey(),
      )
    },
    onSuccess: () => {
      recordLastSubmitted({ ...draft, accountId: activeAccountId })
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasks })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
      toast.success('GPU 调度任务已提交')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '启动调度失败'),
  })

  const pauseMutation = useMutation({
    mutationFn: (id: string) => api.pauseTask(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasks })
      toast.info('调度任务已暂停（绝对截止时间保持不变）')
    },
  })

  const resumeMutation = useMutation({
    mutationFn: (id: string) => api.resumeTask(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasks })
      toast.success('调度任务已恢复')
    },
  })

  const cancelMutation = useMutation({
    mutationFn: (id: string) => api.cancelTask(id),
    onSuccess: () => {
      setCancelConfirmOpen(false)
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasks })
      toast.info('调度任务已取消')
    },
  })

  if (gpusLoading) return <PageLoadingSkeleton cards={5} />
  if (gpusError || !gpusPage) return <ErrorState onRetry={() => void refetchGpus()} />

  const hardwareList = gpusPage.items
  const statsByGpu = new Map((gpuAnalytics?.items ?? []).map((b) => [b.key, b]))
  const hwByGpu = new Map<Gpu, Hardware>(hardwareList.map((h) => [h.gpu, h]))

  const isTaskInFlight =
    activeTask !== null &&
    ['queued', 'requesting', 'waiting', 'paused', 'reconciling'].includes(activeTask.status)

  const elapsedSeconds = activeTask
    ? Math.max(
        0,
        Math.floor(
          ((activeTask.finished_at
            ? new Date(activeTask.finished_at).getTime()
            : nowMs) -
            new Date(activeTask.created_at).getTime()) /
            1000,
        ),
      )
    : 0
  const nextRetrySeconds =
    isTaskInFlight && activeTask?.next_attempt_at
      ? Math.max(0, Math.floor((new Date(activeTask.next_attempt_at).getTime() - nowMs) / 1000))
      : null

  const handleToggleGpu = (gpu: Gpu) => {
    const defaultMinVram = gpu === 'A100' ? 80000 : 0
    if (draft.mode === 'single') {
      updatePolicy({ priority: [{ gpu, min_vram_mib: defaultMinVram }] })
      return
    }
    const exists = draft.policy.priority.some((c) => c.gpu === gpu)
    if (exists) {
      if (draft.policy.priority.length === 1) {
        toast.warning('至少保留一个目标 GPU 型号')
        return
      }
      updatePolicy({
        priority: draft.policy.priority.filter((c) => c.gpu !== gpu),
      })
    } else {
      updatePolicy({
        priority: [...draft.policy.priority, { gpu, min_vram_mib: defaultMinVram }],
      })
    }
  }

  const handleMovePriority = (gpu: Gpu, dir: -1 | 1) => {
    const idx = draft.policy.priority.findIndex((c) => c.gpu === gpu)
    if (idx === -1) return
    const nextIdx = idx + dir
    if (nextIdx < 0 || nextIdx >= draft.policy.priority.length) return
    const copy = [...draft.policy.priority]
    const [moved] = copy.splice(idx, 1)
    copy.splice(nextIdx, 0, moved)
    updatePolicy({ priority: copy })
  }

  const handleDropOn = (targetGpu: Gpu) => {
    if (!draggedGpu || draggedGpu === targetGpu) return
    const copy = [...draft.policy.priority]
    const fromIdx = copy.findIndex((c) => c.gpu === draggedGpu)
    const toIdx = copy.findIndex((c) => c.gpu === targetGpu)
    if (fromIdx === -1 || toIdx === -1) return
    const [moved] = copy.splice(fromIdx, 1)
    copy.splice(toIdx, 0, moved)
    updatePolicy({ priority: copy })
    setDraggedGpu(null)
  }

  return (
    <div className="space-y-4">
      {/* Live Scheduler Task Panel (No fake progress % or queue rank) */}
      {activeTask ? (
        <Panel className="border-accent-border">
          <PanelHeader
            title={
              <div className="flex flex-wrap items-center gap-2">
                <span>{isTaskInFlight ? '当前调度任务' : '最近一次调度任务'}</span>
                <span className="mono-num text-xs font-normal text-text-tertiary">
                  {activeTask.id}
                </span>
                <Badge
                  tone={
                    activeTask.status === 'succeeded' ||
                    activeTask.status === 'requesting' ||
                    activeTask.status === 'waiting' ||
                    activeTask.status === 'queued'
                      ? 'active'
                      : activeTask.status === 'paused' ||
                          activeTask.status === 'reconciling' ||
                          activeTask.status === 'timed_out'
                        ? 'warn'
                        : activeTask.status === 'failed'
                          ? 'danger'
                          : 'neutral'
                  }
                  dot
                  pulse={
                    activeTask.status === 'requesting' ||
                    activeTask.status === 'waiting' ||
                    activeTask.status === 'reconciling'
                  }
                >
                  {activeTask.status}
                </Badge>
              </div>
            }
            description={`顺位：${activeTask.policy.priority.map((c) => c.gpu).join(' -> ')}`}
            action={
              isTaskInFlight ? (
                <div className="flex items-center gap-2">
                  {activeTask.status === 'paused' ? (
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={activeTask.status !== 'paused'}
                      loading={resumeMutation.isPending}
                      onClick={() => resumeMutation.mutate(activeTask.id)}
                    >
                      <Play className="h-3.5 w-3.5" />
                      恢复
                    </Button>
                  ) : (
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={activeTask.status === 'reconciling'}
                      loading={pauseMutation.isPending}
                      onClick={() => pauseMutation.mutate(activeTask.id)}
                    >
                      <Pause className="h-3.5 w-3.5" />
                      暂停
                    </Button>
                  )}
                  <Button
                    variant="danger"
                    size="sm"
                    disabled={activeTask.status === 'reconciling'}
                    onClick={() => setCancelConfirmOpen(true)}
                  >
                    <Square className="h-3 w-3" />
                    取消
                  </Button>
                </div>
              ) : null
            }
          />
          <PanelBody className="space-y-4">
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <div className="rounded-md border border-border-subtle bg-bg-subtle/50 px-3 py-2.5">
                <div className="text-[11px] text-text-tertiary">当前申请型号</div>
                <div className="mono-num mt-1 text-base font-semibold text-text-primary">
                  {activeTask.current_gpu ? `NVIDIA ${activeTask.current_gpu}` : '--'}
                </div>
              </div>
              <div className="rounded-md border border-border-subtle bg-bg-subtle/50 px-3 py-2.5">
                <div className="text-[11px] text-text-tertiary">已等待时间</div>
                <div className="mono-num mt-1 text-base font-semibold text-text-primary">
                  {formatDurationSeconds(elapsedSeconds)}
                </div>
              </div>
              <div className="rounded-md border border-border-subtle bg-bg-subtle/50 px-3 py-2.5">
                <div className="text-[11px] text-text-tertiary">尝试次数</div>
                <div className="mono-num mt-1 text-base font-semibold text-text-primary">
                  {activeTask.attempts} 次
                </div>
              </div>
              <div className="rounded-md border border-border-subtle bg-bg-subtle/50 px-3 py-2.5">
                <div className="text-[11px] text-text-tertiary">下次重试倒计时</div>
                <div className="mono-num mt-1 flex items-center gap-1.5 text-base font-semibold text-accent">
                  <Timer className="h-4 w-4" />
                  {nextRetrySeconds !== null ? formatCountdown(nextRetrySeconds) : '--'}
                </div>
              </div>
            </div>

            {activeTask.error ? (
              <div className="flex items-start gap-2 rounded-md border border-status-warn/30 bg-status-warn-bg px-3 py-2 text-xs text-status-warn">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <div>
                  <span className="font-medium">最近一次错误 ({activeTask.error.code})：</span>
                  <span className="font-mono">{activeTask.error.message}</span>
                </div>
              </div>
            ) : null}

            <LogViewer
              logs={taskLogsPage?.items ?? []}
              title="调度器实时日志"
              maxHeightClass="max-h-52"
            />

            {/* Paginated Dispatch Attempts (GET /api/v1/scheduler/tasks/{id}/attempts) */}
            <div className="rounded-lg border border-border-subtle bg-bg-inset overflow-hidden">
              <div className="flex items-center justify-between border-b border-border-subtle bg-bg-subtle/60 px-3 py-2 text-xs">
                <span className="font-medium text-text-secondary">
                  各次尝试记录 (Attempts · {attemptsPage?.total ?? 0})
                </span>
                {(attemptsPage?.total ?? 0) > attemptsLimit ? (
                  <div className="flex items-center gap-1">
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={attemptsPageIdx === 0}
                      onClick={() => setAttemptsPageIdx((p) => Math.max(0, p - 1))}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </Button>
                    <span className="mono-num text-[11px] text-text-tertiary">
                      {attemptsPageIdx + 1} /{' '}
                      {Math.ceil((attemptsPage?.total ?? 0) / attemptsLimit)}
                    </span>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={(attemptsPageIdx + 1) * attemptsLimit >= (attemptsPage?.total ?? 0)}
                      onClick={() => setAttemptsPageIdx((p) => p + 1)}
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                ) : null}
              </div>
              {(attemptsPage?.items ?? []).length === 0 ? (
                <p className="px-3 py-4 text-center text-xs text-text-tertiary">
                  暂无尝试记录（旧版本任务可能无完整尝试历史）
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-[11px]">
                    <thead className="border-b border-border-subtle text-text-tertiary">
                      <tr>
                        <th className="px-3 py-2 font-medium">#</th>
                        <th className="px-3 py-2 font-medium">目标 GPU</th>
                        <th className="px-3 py-2 font-medium">状态</th>
                        <th className="px-3 py-2 font-medium">错误码</th>
                        <th className="px-3 py-2 font-medium">分配结果</th>
                        <th className="px-3 py-2 font-medium text-right">开始 / 结束</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border-subtle">
                      {(attemptsPage?.items ?? []).map((att) => (
                        <tr key={att.id}>
                          <td className="mono-num px-3 py-2 text-text-secondary">
                            #{att.number}
                          </td>
                          <td className="mono-num px-3 py-2 text-text-primary">{att.gpu}</td>
                          <td className="px-3 py-2">
                            <Badge
                              tone={
                                att.status === 'succeeded'
                                  ? 'active'
                                  : att.status === 'failed'
                                    ? 'danger'
                                    : 'neutral'
                              }
                            >
                              {att.status}
                            </Badge>
                          </td>
                          <td className="mono-num px-3 py-2 text-status-warn">
                            {att.error ?? '--'}
                          </td>
                          <td className="mono-num px-3 py-2 text-text-secondary">
                            {att.allocated_gpu
                              ? `${att.allocated_gpu}${att.vram_mib ? ` (${Math.round(att.vram_mib / 1024)}GB)` : ''}`
                              : att.observed_count != null
                                ? `observed: ${att.observed_count}`
                                : '--'}
                          </td>
                          <td className="mono-num px-3 py-2 text-right text-text-tertiary">
                            {formatDateTime(att.started_at)}
                            {att.finished_at ? ` → ${formatDateTime(att.finished_at)}` : ''}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </PanelBody>
        </Panel>
      ) : null}

      {/* Main Workspace */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="space-y-4 xl:col-span-7">
          <Panel>
            <PanelHeader
              title="选择目标 GPU 硬件"
              description="可选 GPU 为调度请求选项，不保证实时库存"
              action={
                <div className="inline-flex rounded-md border border-border-default bg-bg-inset p-0.5 text-xs">
                  <button
                    type="button"
                    onClick={() =>
                      updateDraft({
                        mode: 'single',
                        policy: {
                          ...draft.policy,
                          priority: [
                            draft.policy.priority[0] ?? { gpu: 'L4', min_vram_mib: 0 },
                          ],
                        },
                      })
                    }
                    className={cn(
                      'rounded-[4px] px-2.5 py-1 font-medium transition-colors cursor-pointer',
                      draft.mode === 'single'
                        ? 'bg-accent text-white'
                        : 'text-text-secondary hover:text-text-primary',
                    )}
                  >
                    单 GPU 模式
                  </button>
                  <button
                    type="button"
                    onClick={() => updateDraft({ mode: 'priority' })}
                    className={cn(
                      'rounded-[4px] px-2.5 py-1 font-medium transition-colors cursor-pointer',
                      draft.mode === 'priority'
                        ? 'bg-accent text-white'
                        : 'text-text-secondary hover:text-text-primary',
                    )}
                  >
                    多 GPU 优先级
                  </button>
                </div>
              }
            />
            <PanelBody className="space-y-2.5">
              {hardwareList.map((hw) => {
                const selectedIdx = draft.policy.priority.findIndex(
                  (c) => c.gpu === hw.gpu,
                )
                const isSelected = selectedIdx !== -1
                const stat = statsByGpu.get(hw.gpu)
                const vramLabel =
                  hw.vram_options_mib.length > 0
                    ? hw.vram_options_mib
                        .map((m) => `${Math.round(m / 1024)}GB`)
                        .join(' / ')
                    : '未知显存'

                return (
                  <button
                    key={hw.gpu}
                    type="button"
                    disabled={!hw.selectable}
                    onClick={() => handleToggleGpu(hw.gpu)}
                    className={cn(
                      'w-full rounded-md border p-3.5 text-left transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed',
                      isSelected
                        ? 'border-accent bg-accent-muted/35'
                        : 'border-border-subtle bg-bg-subtle/30 hover:border-border-default',
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2.5">
                        <span
                          className={cn(
                            'flex h-5 w-5 items-center justify-center rounded-[4px] border text-[11px] font-semibold mono-num',
                            isSelected
                              ? 'border-accent bg-accent text-white'
                              : 'border-border-strong text-transparent',
                          )}
                        >
                          {draft.mode === 'priority' && isSelected ? (
                            selectedIdx + 1
                          ) : (
                            <Check className="h-3 w-3" />
                          )}
                        </span>
                        <span className="text-sm font-semibold text-text-primary">
                          NVIDIA {hw.gpu}
                        </span>
                        <Badge tone="neutral">{vramLabel} VRAM</Badge>
                        {!hw.selectable ? <Badge tone="danger">不可选</Badge> : null}
                      </div>
                      <Badge tone="neutral">{RATE_SOURCE_LABEL[hw.rate.source]}</Badge>
                    </div>

                    <div className="mt-3 grid grid-cols-3 gap-2 border-t border-border-subtle/70 pt-2.5 text-xs">
                      <div>
                        <span className="block text-[10px] text-text-tertiary">参考费率</span>
                        <span className="mono-num font-medium text-text-primary">
                          {hw.rate.cu_per_hour !== null
                            ? formatCuRate(hw.rate.cu_per_hour)
                            : '未知'}
                        </span>
                      </div>
                      <div>
                        <span className="block text-[10px] text-text-tertiary">历史成功率</span>
                        <span className="mono-num font-medium text-accent">
                          {stat && stat.success_ratio !== null
                            ? `${formatNumber(stat.success_ratio * 100, 1)}%`
                            : '--'}
                        </span>
                      </div>
                      <div>
                        <span className="block text-[10px] text-text-tertiary">平均等待</span>
                        <span className="mono-num font-medium text-text-secondary">
                          {stat && stat.average_wait_seconds !== null
                            ? formatDurationSeconds(stat.average_wait_seconds)
                            : '--'}
                        </span>
                      </div>
                    </div>
                  </button>
                )
              })}
            </PanelBody>
          </Panel>

          {/* Priority Queue with Drag & Drop + per-candidate min_vram_mib */}
          {draft.mode === 'priority' ? (
            <Panel>
              <PanelHeader
                title="申请优先级顺位"
                description="拖拽或使用箭头调整顺序；A100 默认 80000 MiB 阈值用于筛选 80GB 显存档位"
              />
              <PanelBody className="space-y-2">
                {draft.policy.priority.map((candidate, index) => {
                  const hw = hwByGpu.get(candidate.gpu)
                  return (
                    <div
                      key={candidate.gpu}
                      draggable
                      onDragStart={() => setDraggedGpu(candidate.gpu)}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={() => handleDropOn(candidate.gpu)}
                      onDragEnd={() => setDraggedGpu(null)}
                      className={cn(
                        'flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-subtle bg-bg-subtle/50 px-3 py-2 text-xs',
                        draggedGpu === candidate.gpu && 'opacity-50 border-accent',
                      )}
                    >
                      <div className="flex items-center gap-2.5">
                        <GripVertical className="h-4 w-4 cursor-grab text-text-tertiary" />
                        <span className="mono-num flex h-5 w-5 items-center justify-center rounded bg-accent-muted text-[11px] font-semibold text-accent">
                          P{index + 1}
                        </span>
                        <span className="font-medium text-text-primary">
                          NVIDIA {candidate.gpu}
                        </span>
                        <span className="mono-num text-text-tertiary">
                          {hw?.rate.cu_per_hour != null
                            ? formatCuRate(hw.rate.cu_per_hour)
                            : '费率未知'}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <label className="flex items-center gap-1 text-[11px] text-text-tertiary">
                          最低 MiB
                          <input
                            type="number"
                            min={0}
                            step={1024}
                            value={candidate.min_vram_mib}
                            onChange={(e) => {
                              const val = Math.max(0, Number(e.target.value) || 0)
                              updatePolicy({
                                priority: draft.policy.priority.map((c) =>
                                  c.gpu === candidate.gpu
                                    ? { ...c, min_vram_mib: val }
                                    : c,
                                ),
                              })
                            }}
                            className="mono-num w-20 rounded border border-border-default bg-bg-inset px-1.5 py-0.5 text-xs text-text-primary"
                          />
                        </label>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`上移 ${candidate.gpu}`}
                          disabled={index === 0}
                          onClick={() => handleMovePriority(candidate.gpu, -1)}
                        >
                          <ArrowUp className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`下移 ${candidate.gpu}`}
                          disabled={index === draft.policy.priority.length - 1}
                          onClick={() => handleMovePriority(candidate.gpu, 1)}
                        >
                          <ArrowDown className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  )
                })}
              </PanelBody>
            </Panel>
          ) : null}
        </div>

        {/* Right 5 cols: Policy & Submit */}
        <div className="xl:col-span-5">
          <Panel className="sticky top-18">
            <PanelHeader
              title="调度策略参数 (Policy)"
              description="自动保存非敏感草稿；自动停止与费用上限由系统设置统一管控"
              action={
                lastSubmitted ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setDraft(lastSubmitted)
                      toast.info('已恢复上一次提交的策略')
                    }}
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    恢复上次
                  </Button>
                ) : null
              }
            />
            <PanelBody className="space-y-4">
              <div>
                <Label htmlFor="sched-account">使用账号</Label>
                <SelectField
                  id="sched-account"
                  value={activeAccountId}
                  onChange={(e) => updateDraft({ accountId: e.target.value })}
                >
                  {(accountsPage?.items ?? []).length === 0 ? (
                    <option value="">暂无已连接账号</option>
                  ) : (
                    (accountsPage?.items ?? []).map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.email ?? a.id} ({a.status})
                      </option>
                    ))
                  )}
                </SelectField>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <Label htmlFor="global-vram">全局最低显存 (MiB)</Label>
                  <Input
                    id="global-vram"
                    type="number"
                    min={0}
                    step={1024}
                    className="mono-num"
                    value={draft.policy.min_vram_mib}
                    onChange={(e) =>
                      updatePolicy({
                        min_vram_mib: Math.max(0, Number(e.target.value) || 0),
                      })
                    }
                  />
                </div>
                <div>
                  <Label htmlFor="max-cu-rate">最高费率 (CU/h)</Label>
                  <Input
                    id="max-cu-rate"
                    type="number"
                    min={0}
                    step={0.5}
                    placeholder="不限制（留空）"
                    className="mono-num"
                    value={draft.policy.max_cu_per_hour ?? ''}
                    onChange={(e) =>
                      updatePolicy({
                        max_cu_per_hour:
                          e.target.value === '' ? null : Number(e.target.value),
                      })
                    }
                  />
                </div>
                <div>
                  <Label htmlFor="max-wait">最大等待时间 (秒)</Label>
                  <Input
                    id="max-wait"
                    type="number"
                    min={60}
                    step={300}
                    className="mono-num"
                    value={draft.policy.max_wait_seconds}
                    onChange={(e) =>
                      updatePolicy({
                        max_wait_seconds: Math.max(60, Number(e.target.value) || 7200),
                      })
                    }
                  />
                </div>
                <div>
                  <Label htmlFor="retry-init">初始重试间隔 (秒)</Label>
                  <Input
                    id="retry-init"
                    type="number"
                    min={10}
                    className="mono-num"
                    value={draft.policy.retry.initial_seconds}
                    onChange={(e) =>
                      updatePolicy({
                        retry: {
                          ...draft.policy.retry,
                          initial_seconds: Math.max(10, Number(e.target.value) || 60),
                        },
                      })
                    }
                  />
                </div>
                <div>
                  <Label htmlFor="retry-cap">最大退避上限 (秒)</Label>
                  <Input
                    id="retry-cap"
                    type="number"
                    min={30}
                    className="mono-num"
                    value={draft.policy.retry.cap_seconds}
                    onChange={(e) =>
                      updatePolicy({
                        retry: {
                          ...draft.policy.retry,
                          cap_seconds: Math.max(30, Number(e.target.value) || 180),
                        },
                      })
                    }
                  />
                </div>
                <div>
                  <Label htmlFor="retry-mult">退避倍率</Label>
                  <Input
                    id="retry-mult"
                    type="number"
                    min={1}
                    max={5}
                    step={0.1}
                    className="mono-num"
                    value={draft.policy.retry.multiplier}
                    onChange={(e) =>
                      updatePolicy({
                        retry: {
                          ...draft.policy.retry,
                          multiplier: Math.max(1, Number(e.target.value) || 2),
                        },
                      })
                    }
                  />
                </div>
              </div>

              <div>
                <Label htmlFor="sched-tpl">申请成功后自动部署模板</Label>
                <SelectField
                  id="sched-tpl"
                  value={draft.templateId ?? ''}
                  onChange={(e) =>
                    updateDraft({ templateId: e.target.value || null })
                  }
                >
                  <option value="">不自动部署</option>
                  {(templatesPage?.items ?? []).map((tpl) => (
                    <option key={tpl.id} value={tpl.id}>
                      {tpl.name} ({tpl.kind})
                    </option>
                  ))}
                </SelectField>
              </div>

              {/* Preflight Result Card (POST /api/v1/scheduler/preflight) */}
              {preflightResult ? (
                <div className="rounded-md border border-border-default bg-bg-inset p-3 text-xs space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 font-semibold text-text-primary">
                      <ShieldCheck className="h-3.5 w-3.5 text-accent" />
                      <span>预检结果 ({preflightResult.provider})</span>
                    </div>
                    <Badge tone={preflightResult.allowed ? 'active' : 'danger'}>
                      {preflightResult.allowed ? '允许提交' : '已阻断'}
                    </Badge>
                  </div>

                  {preflightResult.blockers.length > 0 ? (
                    <div className="rounded border border-status-danger/30 bg-status-danger-bg px-2.5 py-1.5 text-status-danger">
                      阻断原因：{preflightResult.blockers.join(', ')}
                    </div>
                  ) : null}

                  {preflightResult.retry_at ? (
                    <div className="rounded border border-status-warn/30 bg-status-warn-bg px-2.5 py-1.5 text-status-warn">
                      限流最早重试时间 (retry_at)：
                      <span className="mono-num ml-1">
                        {formatDateTime(preflightResult.retry_at)}
                      </span>
                    </div>
                  ) : null}

                  <div className="grid grid-cols-3 gap-2 text-[11px]">
                    <div>
                      <span className="block text-text-tertiary">余额</span>
                      <span className="mono-num text-text-primary">
                        {preflightResult.balance_cu !== null
                          ? formatCu(preflightResult.balance_cu)
                          : '不可用'}
                      </span>
                    </div>
                    <div>
                      <span className="block text-text-tertiary">保留 / 可用预算</span>
                      <span className="mono-num text-text-primary">
                        {formatNumber(preflightResult.reserve_cu, 0)} /{' '}
                        {preflightResult.budget_cu !== null
                          ? formatCu(preflightResult.budget_cu)
                          : '不可用'}
                      </span>
                    </div>
                    <div>
                      <span className="block text-text-tertiary">时长 / 接管</span>
                      <span className="mono-num text-text-secondary">
                        {preflightResult.run_minutes}m / {preflightResult.claim_minutes}m
                      </span>
                    </div>
                  </div>

                  <div className="divide-y divide-border-subtle rounded border border-border-subtle">
                    {preflightResult.candidates.map((cand) => (
                      <div
                        key={cand.gpu}
                        className="flex flex-wrap items-center justify-between gap-2 px-2.5 py-1.5 text-[11px]"
                      >
                        <div className="flex items-center gap-1.5">
                          <span className="mono-num font-semibold text-text-primary">
                            {cand.gpu}
                          </span>
                          <span className="mono-num text-text-tertiary">
                            {cand.rate.cu_per_hour !== null
                              ? `${formatCuRate(cand.rate.cu_per_hour)} (${RATE_SOURCE_LABEL[cand.rate.source]})`
                              : '费率不可用'}
                          </span>
                        </div>
                        <div className="mono-num text-text-secondary">
                          {cand.blockers.length > 0 ? (
                            <span className="text-status-danger">
                              阻断: {cand.blockers.join(', ')}
                            </span>
                          ) : (
                            <span>
                              可运行{' '}
                              {cand.affordable_seconds !== null
                                ? formatDurationSeconds(cand.affordable_seconds)
                                : '不可用'}{' '}
                              · 预计{' '}
                              {cand.projected_cu !== null
                                ? formatCu(cand.projected_cu)
                                : '不可用'}
                            </span>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              <div className="grid grid-cols-1 gap-2 border-t border-border-subtle pt-3 sm:grid-cols-2">
                <Button
                  variant="secondary"
                  size="lg"
                  disabled={draft.policy.priority.length === 0 || !activeAccountId}
                  loading={preflightMutation.isPending}
                  onClick={() => preflightMutation.mutate()}
                >
                  <ShieldCheck className="h-4 w-4" />
                  预检调度 (Preflight)
                </Button>
                <Button
                  variant="primary"
                  size="lg"
                  disabled={
                    isTaskInFlight ||
                    draft.policy.priority.length === 0 ||
                    !activeAccountId
                  }
                  loading={startMutation.isPending}
                  onClick={() => startMutation.mutate()}
                >
                  <Play className="h-4 w-4" />
                  {isTaskInFlight ? '调度进行中' : '开始自动调度申请 GPU'}
                </Button>
              </div>
            </PanelBody>
          </Panel>
        </div>
      </div>

      <ConfirmDialog
        open={cancelConfirmOpen}
        onOpenChange={setCancelConfirmOpen}
        title="取消当前 GPU 调度任务"
        description="取消后将停止后续重试；若此时有在途请求，任务可能短时进入 reconciling 对账状态。"
        confirmLabel="确认取消"
        destructive
        loading={cancelMutation.isPending}
        onConfirm={() => {
          if (activeTask) cancelMutation.mutate(activeTask.id)
        }}
      />
    </div>
  )
}
