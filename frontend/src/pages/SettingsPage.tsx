import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Fingerprint, Save, Server, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, queryKeys } from '@/api/endpoints'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { Input, Label, SelectField } from '@/components/ui/Input'
import { ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import { Switch } from '@/components/ui/Switch'
import { API_BASE_URL, IS_MOCK_MODE } from '@/lib/env'
import { formatDateTime } from '@/lib/utils'
import {
  isWebAuthnSupported,
  parseCreationOptionsFromJSON,
  serializeAttestationCredential,
} from '@/lib/webauthn'
import { useUiStore, type ThemeMode } from '@/stores/uiStore'
import type { PasskeySummary, Settings } from '@/types/api'

export function SettingsPage() {
  const queryClient = useQueryClient()
  const wsState = useUiStore((s) => s.wsState)
  const theme = useUiStore((s) => s.theme)
  const setTheme = useUiStore((s) => s.setTheme)

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: queryKeys.settings,
    queryFn: () => api.getSettings(),
  })

  const { data: health } = useQuery({
    queryKey: queryKeys.health,
    queryFn: () => api.getHealth(),
  })

  const { data: passkeysPage, isLoading: passkeysLoading } = useQuery({
    queryKey: queryKeys.passkeys,
    queryFn: () => api.getPasskeys(),
  })

  const [passkeyLabel, setPasskeyLabel] = React.useState('1Password Passkey')
  const [registeringPasskey, setRegisteringPasskey] = React.useState(false)
  const [deletePasskeyTarget, setDeletePasskeyTarget] =
    React.useState<PasskeySummary | null>(null)

  const deletePasskeyMutation = useMutation({
    mutationFn: (id: string) => api.deletePasskey(id),
    onSuccess: () => {
      setDeletePasskeyTarget(null)
      void queryClient.invalidateQueries({ queryKey: queryKeys.passkeys })
      toast.info('已删除该 Passkey')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '删除 Passkey 失败'),
  })

  const handleRegisterPasskey = async () => {
    if (!isWebAuthnSupported()) {
      toast.error('当前浏览器或环境不支持 WebAuthn Passkey（需要 HTTPS 安全上下文）')
      return
    }
    setRegisteringPasskey(true)
    try {
      const optionsJson = await api.getPasskeyRegisterOptions()
      const publicKey = parseCreationOptionsFromJSON(optionsJson)
      const cred = (await navigator.credentials.create({
        publicKey,
      })) as PublicKeyCredential | null
      if (!cred) {
        toast.info('已取消 Passkey 绑定')
        return
      }
      const serialized = serializeAttestationCredential(cred)
      await api.verifyPasskeyRegister(
        serialized,
        passkeyLabel.trim() || '1Password Passkey',
      )
      setPasskeyLabel('1Password Passkey')
      void queryClient.invalidateQueries({ queryKey: queryKeys.passkeys })
      toast.success('新 Passkey 已绑定，下次可一键登录')
    } catch (err) {
      if (err instanceof DOMException && err.name === 'NotAllowedError') {
        toast.info('已取消 Passkey 注册')
      } else {
        toast.error(err instanceof Error ? err.message : '绑定 Passkey 失败')
      }
    } finally {
      setRegisteringPasskey(false)
    }
  }

  const [draftOverride, setDraftOverride] = React.useState<Partial<Settings>>({})
  const form: Settings | null = data ? { ...data, ...draftOverride } : null
  const updateForm = (patch: Partial<Settings>) =>
    setDraftOverride((prev) => ({ ...prev, ...patch }))

  const saveMutation = useMutation({
    mutationFn: (payload: Settings) => api.updateSettings(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.settings, updated)
      setDraftOverride({})
      toast.success('后端系统设置已保存')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '保存设置失败'),
  })

  if (isLoading || !form) return <PageLoadingSkeleton cards={2} />
  if (isError || !data) return <ErrorState onRetry={() => void refetch()} />

  return (
    <div className="space-y-4 max-w-4xl">
      <Panel>
        <PanelHeader
          title="默认调度与成本保护配置 (Settings)"
          description={
            health?.provider === 'colab'
              ? 'Colab 模式下保存设置仅修改本地策略与低余额告警阈值，不会启用真实 GPU 分配，外部会话保持只读'
              : '对应 GET / PUT /api/v1/settings 契约字段'
          }
          action={
            <Button
              variant="primary"
              size="sm"
              loading={saveMutation.isPending}
              onClick={() => saveMutation.mutate(form)}
            >
              <Save className="h-3.5 w-3.5" />
              保存设置
            </Button>
          }
        />
        <PanelBody className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <Label htmlFor="set-run-mins">默认运行时长 (run_minutes)</Label>
              <Input
                id="set-run-mins"
                type="number"
                className="mono-num"
                min={15}
                value={form.run_minutes}
                onChange={(e) =>
                  updateForm({ run_minutes: Math.max(15, Number(e.target.value) || 120) })
                }
              />
            </div>
            <div>
              <Label htmlFor="set-max-cu">单次消费上限 (max_session_cu)</Label>
              <Input
                id="set-max-cu"
                type="number"
                className="mono-num"
                min={1}
                value={form.max_session_cu}
                onChange={(e) =>
                  updateForm({ max_session_cu: Math.max(1, Number(e.target.value) || 30) })
                }
              />
            </div>
            <div>
              <Label htmlFor="set-reserve-cu">最低余额保护 (reserve_cu)</Label>
              <Input
                id="set-reserve-cu"
                type="number"
                className="mono-num"
                min={0}
                value={form.reserve_cu}
                onChange={(e) =>
                  updateForm({ reserve_cu: Math.max(0, Number(e.target.value) || 50) })
                }
              />
            </div>
            <div>
              <Label htmlFor="set-claim-mins">未接管回收时间 (claim_minutes)</Label>
              <Input
                id="set-claim-mins"
                type="number"
                className="mono-num"
                min={1}
                value={form.claim_minutes}
                onChange={(e) =>
                  updateForm({ claim_minutes: Math.max(1, Number(e.target.value) || 15) })
                }
              />
            </div>
            <div>
              <Label htmlFor="set-max-sess">最大并发实例 (max_sessions)</Label>
              <Input
                id="set-max-sess"
                type="number"
                className="mono-num"
                min={1}
                value={form.max_sessions}
                onChange={(e) =>
                  updateForm({ max_sessions: Math.max(1, Number(e.target.value) || 1) })
                }
              />
            </div>
            <div>
              <Label htmlFor="set-max-req">最大并发调度 (max_concurrent_requests)</Label>
              <Input
                id="set-max-req"
                type="number"
                className="mono-num"
                min={1}
                value={form.max_concurrent_requests}
                onChange={(e) =>
                  updateForm({
                    max_concurrent_requests: Math.max(1, Number(e.target.value) || 1),
                  })
                }
              />
            </div>
          </div>

          <div className="flex items-center justify-between rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-2.5">
            <div>
              <div className="text-xs font-medium text-text-primary">
                部署失败自动释放实例 (release_on_deploy_failure)
              </div>
              <div className="text-[11px] text-text-tertiary">
                当自动部署阶段失败时，立即释放 GPU 运行时避免空转计费
              </div>
            </div>
            <Switch
              aria-label="部署失败自动释放实例"
              checked={form.release_on_deploy_failure}
              onCheckedChange={(checked) =>
                updateForm({ release_on_deploy_failure: checked })
              }
            />
          </div>
        </PanelBody>
      </Panel>

      <Panel>
        <PanelHeader
          title="安全与 Passkey 管理"
          description="绑定 WebAuthn Passkey（支持 1Password、iCloud 钥匙串、Touch ID / Face ID）实现一键登录"
          action={
            <Badge tone={isWebAuthnSupported() ? 'active' : 'neutral'}>
              {isWebAuthnSupported() ? '浏览器支持 WebAuthn' : '当前环境不支持'}
            </Badge>
          }
        />
        <PanelBody className="space-y-4">
          <div className="flex flex-col gap-2.5 sm:flex-row sm:items-end">
            <div className="flex-1">
              <Label htmlFor="passkey-label">Passkey 标签</Label>
              <Input
                id="passkey-label"
                maxLength={64}
                placeholder="例如：1Password Passkey / MacBook Pro"
                value={passkeyLabel}
                onChange={(e) => setPasskeyLabel(e.target.value)}
              />
            </div>
            <Button
              variant="primary"
              size="md"
              loading={registeringPasskey}
              onClick={() => void handleRegisterPasskey()}
            >
              <Fingerprint className="h-4 w-4" />
              绑定新 Passkey（支持 1Password）
            </Button>
          </div>

          <div className="rounded-md border border-border-subtle divide-y divide-border-subtle">
            {passkeysLoading ? (
              <div className="px-3.5 py-4 text-xs text-text-tertiary">正在加载已绑定列表...</div>
            ) : (passkeysPage?.items ?? []).length === 0 ? (
              <div className="px-3.5 py-5 text-center text-xs text-text-tertiary">
                尚未绑定任何 Passkey；绑定后可在登录页一键免密登录。
              </div>
            ) : (
              (passkeysPage?.items ?? []).map((pk) => (
                <div
                  key={pk.id}
                  className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs"
                >
                  <div>
                    <div className="font-medium text-text-primary">{pk.label}</div>
                    <div className="mono-num mt-0.5 text-[11px] text-text-tertiary">
                      创建于 {formatDateTime(pk.created_at)}
                      {pk.last_used_at
                        ? ` · 最近使用 ${formatDateTime(pk.last_used_at)}`
                        : ' · 尚未使用'}
                    </div>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-status-danger hover:text-status-danger"
                    onClick={() => setDeletePasskeyTarget(pk)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    删除
                  </Button>
                </div>
              ))
            )}
          </div>
        </PanelBody>
      </Panel>

      <Panel>
        <PanelHeader title="本地界面外观" description="仅影响当前浏览器主题" />
        <PanelBody className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <Label htmlFor="set-theme">主题模式</Label>
            <SelectField
              id="set-theme"
              value={theme}
              onChange={(e) => setTheme(e.target.value as ThemeMode)}
            >
              <option value="dark">深色模式（默认）</option>
              <option value="light">浅色模式</option>
              <option value="system">跟随系统</option>
            </SelectField>
          </div>
        </PanelBody>
      </Panel>

      <Panel>
        <PanelHeader
          title="系统信息与后端连接状态"
          action={
            <Badge
              tone={
                wsState === 'connected'
                  ? 'active'
                  : wsState === 'reconnecting'
                    ? 'warn'
                    : 'danger'
              }
              dot
            >
              {wsState === 'connected'
                ? 'WebSocket 已连接'
                : wsState === 'reconnecting'
                  ? '正在重连'
                  : wsState === 'auth_failed'
                    ? '认证失败'
                    : '已断开'}
            </Badge>
          }
        />
        <PanelBody className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
          <div className="flex items-center justify-between rounded-md border border-border-subtle px-3 py-2.5">
            <span className="flex items-center gap-2 text-text-secondary">
              <Server className="h-3.5 w-3.5 text-text-tertiary" />
              后端健康状态 / 版本
            </span>
            <span className="mono-num font-medium text-text-primary">
              {health ? `${health.status} · v${health.version}` : '--'}
            </span>
          </div>
          <div className="flex items-center justify-between rounded-md border border-border-subtle px-3 py-2.5">
            <span className="text-text-secondary">Provider 模式</span>
            <Badge
              tone={
                health?.provider === 'colab'
                  ? 'active'
                  : health?.provider === 'mock'
                    ? 'warn'
                    : 'danger'
              }
            >
              {health?.provider ?? 'unknown'}
            </Badge>
          </div>
          <div className="flex items-center justify-between rounded-md border border-border-subtle px-3 py-2.5">
            <span className="text-text-secondary">API 前缀</span>
            <span className="mono-num text-text-primary">{API_BASE_URL}</span>
          </div>
          <div className="flex items-center justify-between rounded-md border border-border-subtle px-3 py-2.5">
            <span className="text-text-secondary">前端数据源</span>
            <Badge tone={IS_MOCK_MODE ? 'warn' : 'active'}>
              {IS_MOCK_MODE ? '独立 Mock API' : '真实后端 API'}
            </Badge>
          </div>
        </PanelBody>
      </Panel>

      <ConfirmDialog
        open={Boolean(deletePasskeyTarget)}
        onOpenChange={(open) => {
          if (!open) setDeletePasskeyTarget(null)
        }}
        title={`删除 Passkey「${deletePasskeyTarget?.label ?? ''}」`}
        description="删除后该凭证将无法再用于登录 Colab Pilot，不影响已绑定的其他 Passkey 或 Operator Token。"
        confirmLabel="确认删除"
        destructive
        loading={deletePasskeyMutation.isPending}
        onConfirm={() => {
          if (deletePasskeyTarget) deletePasskeyMutation.mutate(deletePasskeyTarget.id)
        }}
      />
    </div>
  )
}
