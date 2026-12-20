import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ExternalLink,
  LogIn,
  LogOut,
  RefreshCw,
  ShieldCheck,
  Zap,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, queryKeys } from '@/api/endpoints'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { Dialog, DialogContent } from '@/components/ui/Dialog'
import { Input, Label } from '@/components/ui/Input'
import { EmptyState, ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import { formatCuRate, formatDateTime, formatNumber, formatRelativeTime } from '@/lib/utils'
import type { Account, OAuthStartResponse } from '@/types/api'

export function AccountPage() {
  const queryClient = useQueryClient()
  const [oauthFlow, setOauthFlow] = React.useState<OAuthStartResponse | null>(null)
  const [oauthCode, setOauthCode] = React.useState('')
  const [logoutTarget, setLogoutTarget] = React.useState<Account | null>(null)

  const { data: page, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: queryKeys.accounts,
    queryFn: () => api.getAccounts(),
  })

  const startOAuthMutation = useMutation({
    mutationFn: () => api.startGoogleOAuth(),
    onSuccess: (flow) => {
      setOauthFlow(flow)
      setOauthCode('')
      window.open(flow.authorization_url, '_blank', 'noopener,noreferrer')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '启动 Google OAuth 失败'),
  })

  const completeOAuthMutation = useMutation({
    mutationFn: () => {
      if (!oauthFlow) throw new Error('OAuth 流程未初始化')
      return api.completeGoogleOAuth({
        flow_id: oauthFlow.flow_id,
        code: oauthCode.trim(),
      })
    },
    onSuccess: () => {
      setOauthFlow(null)
      setOauthCode('')
      void queryClient.invalidateQueries({ queryKey: queryKeys.accounts })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
      toast.success('Google 账号授权成功')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '提交授权码失败'),
  })

  const logoutMutation = useMutation({
    mutationFn: (id: string) => api.logoutAccount(id),
    onSuccess: () => {
      setLogoutTarget(null)
      void queryClient.invalidateQueries({ queryKey: queryKeys.accounts })
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard })
      toast.info('已退出该 Google 账号授权')
    },
    onError: (err) => {
      setLogoutTarget(null)
      toast.error(err instanceof Error ? err.message : '退出登录失败')
    },
  })

  if (isLoading) return <PageLoadingSkeleton cards={2} />
  if (isError || !page) return <ErrorState onRetry={() => void refetch()} />

  const accounts = page.items

  return (
    <div className="space-y-4 max-w-4xl">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border-subtle bg-bg-surface px-4 py-3">
        <div className="text-xs text-text-secondary">
          Google OAuth 凭据完全由 VPS 后端托管，前端仅提交一次性授权码，绝不存储或记录令牌。
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            loading={isFetching}
            onClick={() => void refetch()}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            刷新状态
          </Button>
          <Button
            variant="primary"
            size="sm"
            loading={startOAuthMutation.isPending}
            onClick={() => startOAuthMutation.mutate()}
          >
            <LogIn className="h-3.5 w-3.5" />
            Google OAuth 登录
          </Button>
        </div>
      </div>

      {accounts.length === 0 ? (
        <EmptyState
          title="尚未连接 Google 账号"
          description="点击「Google OAuth 登录」，在新标签页完成授权并将返回的一次性授权码提交给后端。"
          action={
            <Button
              variant="primary"
              size="sm"
              loading={startOAuthMutation.isPending}
              onClick={() => startOAuthMutation.mutate()}
            >
              立即授权登录
            </Button>
          }
        />
      ) : (
        accounts.map((acc) => {
          const isExpired = acc.status === 'expired' || acc.status === 'unavailable'
          return (
            <Panel key={acc.id}>
              <PanelHeader
                title={
                  <div className="flex flex-wrap items-center gap-2">
                    <span>{acc.email ?? acc.id}</span>
                    <Badge
                      tone={
                        acc.status === 'connected'
                          ? 'active'
                          : acc.status === 'expired'
                            ? 'danger'
                            : 'warn'
                      }
                      dot
                    >
                      {acc.status === 'connected'
                        ? '授权有效'
                        : acc.status === 'expired'
                          ? '授权已失效'
                          : '状态不可用'}
                    </Badge>
                  </div>
                }
                description={`账号 ID: ${acc.id}${acc.sampled_at ? ` · 采样于 ${formatRelativeTime(acc.sampled_at)}` : ''}`}
                action={
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => setLogoutTarget(acc)}
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    退出登录
                  </Button>
                }
              />
              <PanelBody className="space-y-4">
                {isExpired ? (
                  <div
                    role="alert"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-status-danger/30 bg-status-danger-bg px-3 py-2 text-xs text-status-danger"
                  >
                    <div className="flex items-center gap-2">
                      <AlertTriangle className="h-4 w-4 shrink-0" />
                      <span>Google 授权已失效，请重新完成 OAuth 授权。</span>
                    </div>
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => startOAuthMutation.mutate()}
                    >
                      重新授权
                    </Button>
                  </div>
                ) : null}

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-3">
                    <div className="flex items-center gap-1.5 text-[11px] text-text-tertiary">
                      <Zap className="h-3.5 w-3.5 text-accent" />
                      CU 余额
                    </div>
                    <div className="mono-num mt-1.5 text-lg font-semibold text-text-primary">
                      {acc.balance_cu !== null ? `${formatNumber(acc.balance_cu, 2)} CU` : '不可用'}
                    </div>
                  </div>
                  <div className="rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-3">
                    <div className="text-[11px] text-text-tertiary">账号总消耗速率</div>
                    <div className="mono-num mt-1.5 text-lg font-semibold text-text-primary">
                      {acc.rate.cu_per_hour !== null
                        ? formatCuRate(acc.rate.cu_per_hour)
                        : '不可用'}
                    </div>
                    <div className="mt-0.5 text-[11px] text-text-tertiary">
                      来源：{acc.rate.source}
                    </div>
                  </div>
                  <div className="rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-3">
                    <div className="text-[11px] text-text-tertiary">当前分配实例数</div>
                    <div className="mono-num mt-1.5 text-lg font-semibold text-text-primary">
                      {acc.assignment_count !== null ? acc.assignment_count : '不可用'}
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-1.5 text-[11px] text-text-tertiary">
                  <ShieldCheck className="h-3.5 w-3.5 text-accent" />
                  <span>账号级速率覆盖该账号下的所有 Colab 运行时分配；退出登录前需先释放由 Colab Pilot 管理的实例。</span>
                </div>
              </PanelBody>
            </Panel>
          )
        })
      )}

      {/* Two-step Google OAuth Code Exchange Dialog */}
      <Dialog
        open={Boolean(oauthFlow)}
        onOpenChange={(open) => {
          if (!open) {
            setOauthFlow(null)
            setOauthCode('')
          }
        }}
      >
        <DialogContent
          title="完成 Google OAuth 授权"
          description={
            oauthFlow
              ? `请在新标签页完成登录，并在 ${formatDateTime(oauthFlow.expires_at)} 前将一次性授权码粘贴至此提交。`
              : undefined
          }
        >
          {oauthFlow ? (
            <form
              className="space-y-3.5"
              onSubmit={(e) => {
                e.preventDefault()
                if (!oauthCode.trim()) return
                completeOAuthMutation.mutate()
              }}
            >
              <div className="flex items-center justify-between rounded-md border border-border-subtle bg-bg-subtle/40 px-3 py-2 text-xs">
                <span className="mono-num text-text-tertiary">Flow: {oauthFlow.flow_id}</span>
                <Button asChild variant="outline" size="sm">
                  <a
                    href={oauthFlow.authorization_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    重新打开授权页
                    <ExternalLink className="h-3 w-3" />
                  </a>
                </Button>
              </div>
              <div>
                <Label htmlFor="oauth-code">一次性授权码 (Authorization Code)</Label>
                <Input
                  id="oauth-code"
                  type="password"
                  autoComplete="off"
                  placeholder="粘贴 Google 返回的授权码"
                  value={oauthCode}
                  onChange={(e) => setOauthCode(e.target.value)}
                />
              </div>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => {
                    setOauthFlow(null)
                    setOauthCode('')
                  }}
                >
                  取消
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  disabled={!oauthCode.trim()}
                  loading={completeOAuthMutation.isPending}
                >
                  提交完成授权
                </Button>
              </div>
            </form>
          ) : null}
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={Boolean(logoutTarget)}
        onOpenChange={(open) => {
          if (!open) setLogoutTarget(null)
        }}
        title={`退出账号 ${logoutTarget?.email ?? logoutTarget?.id ?? ''}`}
        description="若该账号下仍有由 Colab Pilot 托管的运行中实例或未决分配，后端将拒绝退出请求。"
        confirmLabel="确认退出"
        destructive
        loading={logoutMutation.isPending}
        onConfirm={() => {
          if (logoutTarget) logoutMutation.mutate(logoutTarget.id)
        }}
      />
    </div>
  )
}
