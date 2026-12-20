import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  ChevronLeft,
  ChevronRight,
  Download,
  FileText,
  RotateCcw,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { api, queryKeys } from '@/api/endpoints'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { Dialog, DialogContent } from '@/components/ui/Dialog'
import { Input, SelectField } from '@/components/ui/Input'
import { LogViewer } from '@/components/ui/LogViewer'
import { EmptyState, ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import {
  downloadFile,
  formatCu,
  formatDateTime,
  formatDurationSeconds,
} from '@/lib/utils'
import { useDraftStore } from '@/stores/draftStore'
import type { Gpu, HistoryItem } from '@/types/api'

export function HistoryPage() {
  const navigate = useNavigate()
  const setSchedulerDraft = useDraftStore((s) => s.setSchedulerDraft)

  const [gpu, setGpu] = React.useState<Gpu | 'ALL'>('ALL')
  const [status, setStatus] = React.useState<string>('ALL')
  const [dateFrom, setDateFrom] = React.useState('')
  const [dateTo, setDateTo] = React.useState('')
  const [page, setPage] = React.useState(1)
  const pageSize = 10

  const [inspectItem, setInspectItem] = React.useState<HistoryItem | null>(null)

  const queryParams = {
    limit: pageSize,
    offset: (page - 1) * pageSize,
    gpu: gpu === 'ALL' ? undefined : gpu,
    status: status === 'ALL' ? undefined : status,
    from: dateFrom ? new Date(`${dateFrom}T00:00:00Z`).toISOString() : undefined,
    to: dateTo ? new Date(`${dateTo}T23:59:59Z`).toISOString() : undefined,
  }

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: queryKeys.history(queryParams),
    queryFn: () => api.getHistory(queryParams),
  })

  const inspectTaskId = inspectItem?.task?.id
  const inspectSessionId = inspectItem?.session?.id

  const { data: logsPage } = useQuery({
    queryKey: inspectSessionId
      ? queryKeys.sessionLogs(inspectSessionId)
      : queryKeys.taskLogs(inspectTaskId ?? 'none'),
    queryFn: () =>
      inspectSessionId
        ? api.getSessionLogs(inspectSessionId)
        : api.getTaskLogs(inspectTaskId!),
    enabled: Boolean(inspectSessionId || inspectTaskId),
  })

  const handleExportCsv = () => {
    if (!data || data.items.length === 0) return
    const headers = ['Task ID', 'Session ID', 'GPU', 'Status', 'Wait(s)', 'Uptime(s)', 'Measured CU']
    const rows = data.items.map((item) => [
      item.task?.id ?? '',
      item.session?.id ?? '',
      item.session?.gpu ?? item.task?.current_gpu ?? '',
      item.task?.status ?? item.session?.status ?? '',
      item.wait_seconds !== null ? String(item.wait_seconds) : '',
      item.session?.uptime_seconds !== null && item.session?.uptime_seconds !== undefined
        ? String(item.session.uptime_seconds)
        : '',
      item.measured_cu !== null ? String(item.measured_cu) : '',
    ])
    const csv = [headers, ...rows]
      .map((line) => line.map((cell) => `"${cell.replace(/"/g, '""')}"`).join(','))
      .join('\n')
    downloadFile(
      `colab-pilot-history-${new Date().toISOString().slice(0, 10)}.csv`,
      `\uFEFF${csv}`,
      'text/csv;charset=utf-8',
    )
    toast.success('已导出当前页历史记录 CSV')
  }

  const handleReapply = (item: HistoryItem) => {
    if (!item.task) {
      toast.info('该记录无关联调度策略，无法复现')
      return
    }
    setSchedulerDraft({
      mode: item.task.policy.priority.length > 1 ? 'priority' : 'single',
      accountId: item.task.account_id,
      templateId: item.task.template_id,
      policy: item.task.policy,
    })
    toast.success(`已载入任务 ${item.task.id} 的调度策略`)
    navigate('/scheduler')
  }

  if (isLoading) return <PageLoadingSkeleton cards={3} />
  if (isError || !data) return <ErrorState onRetry={() => void refetch()} />

  const totalPages = Math.max(1, Math.ceil(data.total / pageSize))

  return (
    <div className="space-y-4">
      <Panel>
        <PanelBody className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <SelectField
            aria-label="按 GPU 筛选"
            value={gpu}
            onChange={(e) => {
              setGpu(e.target.value as Gpu | 'ALL')
              setPage(1)
            }}
          >
            <option value="ALL">全部 GPU</option>
            <option value="T4">NVIDIA T4</option>
            <option value="L4">NVIDIA L4</option>
            <option value="G4">NVIDIA G4</option>
            <option value="A100">NVIDIA A100</option>
            <option value="H100">NVIDIA H100</option>
          </SelectField>
          <SelectField
            aria-label="按状态筛选"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value)
              setPage(1)
            }}
          >
            <option value="ALL">全部状态</option>
            <option value="succeeded">succeeded</option>
            <option value="timed_out">timed_out</option>
            <option value="failed">failed</option>
            <option value="cancelled">cancelled</option>
            <option value="released">released</option>
          </SelectField>
          <Input
            type="date"
            aria-label="起始日期 (UTC)"
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value)
              setPage(1)
            }}
          />
          <Input
            type="date"
            aria-label="结束日期 (UTC)"
            value={dateTo}
            onChange={(e) => {
              setDateTo(e.target.value)
              setPage(1)
            }}
          />
        </PanelBody>
      </Panel>

      <Panel>
        <PanelHeader
          title={`运行历史 (${data.total})`}
          description="按 limit/offset 分页，按最新时间倒序排列"
          action={
            <Button
              variant="secondary"
              size="sm"
              disabled={data.items.length === 0}
              onClick={handleExportCsv}
            >
              <Download className="h-3.5 w-3.5" />
              导出 CSV
            </Button>
          }
        />

        {data.items.length === 0 ? (
          <PanelBody>
            <EmptyState
              title="没有匹配的历史记录"
              description="尝试调整 GPU、状态或日期区间筛选条件。"
            />
          </PanelBody>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-border-subtle bg-bg-subtle/50 text-[11px] text-text-tertiary">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">任务 / 实例</th>
                    <th className="px-4 py-2.5 font-medium">GPU</th>
                    <th className="px-4 py-2.5 font-medium">状态</th>
                    <th className="px-4 py-2.5 font-medium text-right">等待时长</th>
                    <th className="px-4 py-2.5 font-medium text-right">运行时长</th>
                    <th className="px-4 py-2.5 font-medium text-right">实测消费</th>
                    <th className="px-4 py-2.5 font-medium text-right">时间</th>
                    <th className="px-4 py-2.5 font-medium text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  {data.items.map((item, idx) => {
                    const key = item.session?.id ?? item.task?.id ?? `h-${idx}`
                    const gpuVal = item.session?.gpu ?? item.task?.current_gpu ?? '--'
                    const stVal = item.task?.status ?? item.session?.status ?? 'unknown'
                    const at = item.task?.created_at ?? item.session?.started_at
                    return (
                      <tr key={key} className="hover:bg-bg-subtle/40 transition-colors">
                        <td className="mono-num px-4 py-2.5">
                          <div className="font-medium text-text-primary">
                            {item.session?.id ?? item.task?.id ?? '--'}
                          </div>
                          {item.session?.region ? (
                            <div className="text-[11px] text-text-tertiary">
                              {item.session.region}
                            </div>
                          ) : null}
                        </td>
                        <td className="px-4 py-2.5 text-text-secondary">{gpuVal}</td>
                        <td className="px-4 py-2.5">
                          <Badge
                            tone={
                              stVal === 'succeeded' || stVal === 'released'
                                ? 'active'
                                : stVal === 'timed_out'
                                  ? 'warn'
                                  : stVal === 'failed'
                                    ? 'danger'
                                    : 'neutral'
                            }
                          >
                            {stVal}
                          </Badge>
                        </td>
                        <td className="mono-num px-4 py-2.5 text-right text-text-secondary">
                          {item.wait_seconds !== null
                            ? formatDurationSeconds(item.wait_seconds)
                            : '--'}
                        </td>
                        <td className="mono-num px-4 py-2.5 text-right text-text-secondary">
                          {item.session?.uptime_seconds != null
                            ? formatDurationSeconds(item.session.uptime_seconds)
                            : '--'}
                        </td>
                        <td className="mono-num px-4 py-2.5 text-right text-text-primary">
                          {item.measured_cu !== null ? formatCu(item.measured_cu) : '不可用'}
                        </td>
                        <td className="mono-num px-4 py-2.5 text-right text-text-tertiary">
                          {at ? formatDateTime(at) : '--'}
                        </td>
                        <td className="px-4 py-2.5 text-right">
                          <div className="inline-flex items-center gap-1">
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setInspectItem(item)}
                            >
                              <FileText className="h-3.5 w-3.5" />
                              日志
                            </Button>
                            {item.task ? (
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => handleReapply(item)}
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                                重新申请
                              </Button>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>

            <div className="flex items-center justify-between border-t border-border-subtle px-4 py-2.5 text-xs text-text-secondary">
              <span className="mono-num">
                第 {page} / {totalPages} 页 · 共 {data.total} 条
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  上一页
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                >
                  下一页
                  <ChevronRight className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
          </>
        )}
      </Panel>

      <Dialog
        open={Boolean(inspectItem)}
        onOpenChange={(open) => {
          if (!open) setInspectItem(null)
        }}
      >
        <DialogContent
          className="max-w-2xl"
          title={`历史日志 · ${inspectSessionId ?? inspectTaskId ?? ''}`}
        >
          <LogViewer logs={logsPage?.items ?? []} maxHeightClass="max-h-80" />
        </DialogContent>
      </Dialog>
    </div>
  )
}
