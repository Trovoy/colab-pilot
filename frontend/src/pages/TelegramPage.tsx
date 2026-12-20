import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Lock, Send, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'
import { generateIdempotencyKey } from '@/api/client'
import { api, queryKeys } from '@/api/endpoints'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import { Switch } from '@/components/ui/Switch'
import type { NotificationEvent } from '@/types/api'

const NOTIFICATION_ROWS: Array<{
  key: NotificationEvent
  label: string
  description: string
}> = [
  { key: 'task.started', label: '开始 GPU 调度', description: '新调度任务启动并开始尝试申请算力' },
  { key: 'task.succeeded', label: 'GPU 申请成功', description: '调度器成功分配到符合条件的 GPU 运行时' },
  { key: 'task.timed_out', label: 'GPU 调度超时', description: '达到最大等待时间仍未获取到可用 GPU' },
  { key: 'task.failed', label: 'GPU 调度失败', description: '配额不足、权限异常或不可恢复错误' },
  { key: 'deployment.started', label: '开始应用部署', description: '向运行实例发起应用模板部署' },
  { key: 'deployment.succeeded', label: '应用部署完成', description: '部署阶段全部完成并通过检查' },
  { key: 'deployment.failed', label: '应用部署失败', description: '依赖安装、模型下载或启动服务失败' },
  { key: 'account.low_balance', label: '低 CU 余额预警', description: '账号剩余 CU 低于系统保留阈值' },
  { key: 'account.auth_expired', label: 'Google 授权失效', description: 'OAuth 令牌失效，需要重新授权登录' },
  { key: 'session.stopping', label: '实例即将停止', description: '触发自动停止或收到停止指令进入 releasing' },
  { key: 'session.disconnected', label: '实例连接断开', description: '运行中心跳中断或远端连接丢失' },
  { key: 'session.released', label: '实例已释放', description: '远端运行时已确认彻底释放并停止计费' },
]

export function TelegramPage() {
  const queryClient = useQueryClient()

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: queryKeys.telegram,
    queryFn: () => api.getTelegram(),
  })

  const updateMutation = useMutation({
    mutationFn: (payload: {
      enabled: boolean
      events?: Partial<Record<NotificationEvent, boolean>>
    }) => api.updateTelegram(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.telegram, updated)
      toast.success('Telegram 通知配置已更新')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '更新配置失败'),
  })

  const testMutation = useMutation({
    mutationFn: () => api.testTelegram(generateIdempotencyKey()),
    onSuccess: (ack) => {
      toast.success(`测试消息已发送（确认 ID: ${ack.id}）`)
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '测试消息发送失败'),
  })

  if (isLoading) return <PageLoadingSkeleton cards={2} />
  if (isError || !data) return <ErrorState onRetry={() => void refetch()} />

  const eventMap = data.events ?? {}

  const handleToggleMaster = (nextEnabled: boolean) => {
    updateMutation.mutate({ enabled: nextEnabled })
  }

  const handleToggleEvent = (key: NotificationEvent, checked: boolean) => {
    // Always preserve current enabled value per docs/frontend-integration.md
    updateMutation.mutate({
      enabled: data.enabled,
      events: { [key]: checked },
    })
  }

  return (
    <div className="space-y-4 max-w-4xl">
      <Panel>
        <PanelHeader
          title="Telegram Bot 状态与连通性测试"
          description="Bot Token 与白名单数字 User ID 均由 VPS 服务端安全托管"
          action={
            <div className="flex items-center gap-2">
              <Badge
                tone={
                  data.connected ? 'active' : data.configured ? 'warn' : 'neutral'
                }
                dot
              >
                {data.connected
                  ? 'Bot 已连接'
                  : data.configured
                    ? '已配置未连接'
                    : '服务端未配置'}
              </Badge>
              <Button
                variant="secondary"
                size="sm"
                disabled={!data.configured || !data.enabled}
                loading={testMutation.isPending}
                onClick={() => testMutation.mutate()}
              >
                <Send className="h-3.5 w-3.5" />
                发送测试消息
              </Button>
            </div>
          }
        />
        <PanelBody className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-3">
              <div className="text-[11px] text-text-tertiary">服务端凭据</div>
              <div className="mt-1 flex items-center gap-1.5 text-sm font-semibold text-text-primary">
                <ShieldCheck className="h-4 w-4 text-accent" />
                {data.configured ? '已配置' : '未配置'}
              </div>
            </div>
            <div className="rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-3">
              <div className="text-[11px] text-text-tertiary">主推送开关</div>
              <div className="mt-1 text-sm font-semibold text-text-primary">
                {data.enabled ? '已启用' : '已停用'}
              </div>
            </div>
            <div className="rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-3">
              <div className="text-[11px] text-text-tertiary">连接状态</div>
              <div className="mt-1 text-sm font-semibold text-text-primary">
                {data.connected ? '在线' : '离线'}
              </div>
            </div>
          </div>

          <div className="flex items-center justify-between rounded-md border border-border-subtle bg-bg-subtle/30 px-4 py-3">
            <div>
              <div className="text-xs font-medium text-text-primary">启用 Telegram 通知主开关</div>
              <div className="mt-0.5 text-[11px] text-text-tertiary">
                关闭后将暂停事件推送；仅在用户主动点击「发送测试消息」时才会调用 POST /api/v1/telegram/test（Mock 模式下若后端已配置真实通道也可能真实发送）
              </div>
            </div>
            <Switch
              aria-label="启用 Telegram 通知主开关"
              disabled={!data.configured || updateMutation.isPending}
              checked={data.enabled}
              onCheckedChange={handleToggleMaster}
            />
          </div>

          <div className="flex items-start gap-2.5 rounded-md border border-border-subtle bg-bg-inset px-3.5 py-2.5 text-xs text-text-secondary">
            <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-text-tertiary" />
            <span>
              Token 与白名单 User ID 仅保存在服务端，前端不接收也不提交自定义目标地址或自定义测试文本。
            </span>
          </div>
        </PanelBody>
      </Panel>

      {/* 12 Notification Event Preferences */}
      <Panel>
        <PanelHeader
          title="通知事件独立配置 (12 项)"
          description="按事件键增量合并更新，未传字段保持原值；默认全部开启"
        />
        <PanelBody className="divide-y divide-border-subtle p-0">
          {NOTIFICATION_ROWS.map((row) => {
            const checked = eventMap[row.key] ?? true
            return (
              <div
                key={row.key}
                className="flex items-center justify-between gap-4 px-4 py-3"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-medium text-text-primary">
                      {row.label}
                    </span>
                    <span className="mono-num text-[10px] text-text-tertiary">
                      {row.key}
                    </span>
                  </div>
                  <div className="mt-0.5 text-[11px] text-text-tertiary">
                    {row.description}
                  </div>
                </div>
                <Switch
                  aria-label={row.label}
                  disabled={!data.configured || updateMutation.isPending}
                  checked={checked}
                  onCheckedChange={(next) => handleToggleEvent(row.key, next)}
                />
              </div>
            )
          })}
        </PanelBody>
      </Panel>
    </div>
  )
}
