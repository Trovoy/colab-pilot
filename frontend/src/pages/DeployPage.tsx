import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  Circle,
  FileCode2,
  KeyRound,
  Loader2,
  MinusCircle,
  RefreshCw,
  Rocket,
  Save,
  Square,
  XCircle,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { generateIdempotencyKey } from '@/api/client'
import { api, queryKeys } from '@/api/endpoints'
import { SchemaForm } from '@/components/deploy/SchemaForm'
import {
  getSchemaDefaults,
  pickAllowedSchemaParams,
  validateSchemaParams,
} from '@/components/deploy/schemaUtils'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Panel, PanelBody, PanelHeader } from '@/components/ui/Card'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { Input, Label, SelectField } from '@/components/ui/Input'
import { LogViewer } from '@/components/ui/LogViewer'
import { EmptyState, ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import { cn, formatDateTime } from '@/lib/utils'
import { useDraftStore } from '@/stores/draftStore'
import type {
  Deployment,
  DeploymentState,
  Kind,
  ScalarParamValue,
  StageName,
  StageStatus,
} from '@/types/api'

const KIND_LABELS: Record<Kind, string> = {
  clean: '纯净 GPU',
  comfyui: 'ComfyUI',
  minimax_h3: 'MiniMax H3 Video Studio',
  llama_cpp: 'llama.cpp',
  jupyter: 'Jupyter Notebook',
  plugin: '自定义插件',
}

const STAGE_LABELS: Record<StageName, string> = {
  acquire_runtime: '获取运行时',
  check_hardware: '检查硬件',
  install_dependencies: '安装依赖',
  download_model: '下载模型',
  start_service: '启动服务',
  health_check: '健康检查',
  complete: '部署完成',
}

const STAGE_STATUS_TEXT: Record<StageStatus, string> = {
  pending: '等待中',
  running: '执行中',
  succeeded: '已完成',
  failed: '失败',
  skipped: '已跳过',
  cancelled: '已取消',
}

const DEPLOY_STATUS_BADGE: Record<
  DeploymentState,
  { label: string; tone: 'active' | 'info' | 'warn' | 'danger' | 'neutral' }
> = {
  pending: { label: '等待执行', tone: 'info' },
  running: { label: '部署中', tone: 'active' },
  succeeded: { label: '部署完成', tone: 'active' },
  failed: { label: '部署失败', tone: 'danger' },
  cancelled: { label: '已取消', tone: 'warn' },
}

function formatDeploymentError(err: Deployment['error']): string | null {
  if (!err) return null
  if (typeof err === 'string') return err
  return `[${err.code}] ${err.message} (${err.request_id})`
}

export function DeployPage() {
  const queryClient = useQueryClient()
  const savedSessionId = useDraftStore((s) => s.deploySelectedSessionId)
  const savedTemplateId = useDraftStore((s) => s.deploySelectedTemplateId)
  const setDeploySelection = useDraftStore((s) => s.setDeploySelection)

  const [selectedKind, setSelectedKind] = React.useState<Kind>('clean')
  const [draftName, setDraftName] = React.useState('')
  const [paramOverridesByKind, setParamOverridesByKind] = React.useState<
    Record<string, Record<string, ScalarParamValue>>
  >({})
  const [formErrors, setFormErrors] = React.useState<Record<string, string>>({})
  const [cancelDialogOpen, setCancelDialogOpen] = React.useState(false)

  const { data: health } = useQuery({
    queryKey: queryKeys.health,
    queryFn: () => api.getHealth(),
  })

  const {
    data: schemasPage,
    isLoading: schemasLoading,
    isError: schemasError,
    refetch: refetchSchemas,
  } = useQuery({
    queryKey: queryKeys.pluginSchemas(),
    queryFn: () => api.getPluginSchemas(),
  })

  const { data: templatesPage } = useQuery({
    queryKey: queryKeys.templates,
    queryFn: () => api.getTemplates(),
  })

  const { data: sessionsPage } = useQuery({
    queryKey: queryKeys.sessions,
    queryFn: () => api.getSessions(),
  })

  const { data: deploymentsPage } = useQuery({
    queryKey: queryKeys.deployments,
    queryFn: () => api.getDeployments(),
    refetchInterval: 4000,
  })

  const { data: lastDeployment } = useQuery({
    queryKey: queryKeys.lastDeployment,
    queryFn: () => api.getLastDeployment(),
    refetchInterval: 4000,
  })

  const schemas = React.useMemo(() => schemasPage?.items ?? [], [schemasPage])
  const templates = React.useMemo(() => templatesPage?.items ?? [], [templatesPage])
  const activeSchema = React.useMemo(
    () => schemas.find((s) => s.kind === selectedKind) ?? schemas[0] ?? null,
    [schemas, selectedKind],
  )

  const activePilotSessions = React.useMemo(
    () =>
      (sessionsPage?.items ?? []).filter(
        (s) => s.ownership === 'pilot' && (s.status === 'active' || s.status === 'unclaimed'),
      ),
    [sessionsPage],
  )

  const selectedSessionId =
    savedSessionId && activePilotSessions.some((s) => s.id === savedSessionId)
      ? savedSessionId
      : (activePilotSessions[0]?.id ?? '')

  const matchingTemplates = React.useMemo(
    () => templates.filter((t) => t.kind === activeSchema?.kind),
    [templates, activeSchema],
  )

  const selectedTemplateId =
    savedTemplateId && matchingTemplates.some((t) => t.id === savedTemplateId)
      ? savedTemplateId
      : (matchingTemplates[0]?.id ?? '')

  // Preview deployment plan for the selected saved template (descriptive only)
  const { data: templatePlan } = useQuery({
    queryKey: queryKeys.templatePlan(selectedTemplateId || 'none'),
    queryFn: () => api.getTemplatePlan(selectedTemplateId),
    enabled: Boolean(selectedTemplateId),
  })

  const formValues = React.useMemo(() => {
    if (!activeSchema) return {}
    return getSchemaDefaults(
      activeSchema.parameters_schema,
      paramOverridesByKind[activeSchema.kind],
    )
  }, [activeSchema, paramOverridesByKind])

  const currentDeployment = lastDeployment ?? deploymentsPage?.items[0] ?? null
  const isDeploymentActive =
    currentDeployment !== null &&
    (currentDeployment.status === 'pending' || currentDeployment.status === 'running')

  const { data: deployLogsPage } = useQuery({
    queryKey: queryKeys.deploymentLogs(currentDeployment?.id ?? 'none'),
    queryFn: () => api.getDeploymentLogs(currentDeployment!.id),
    enabled: Boolean(currentDeployment?.id),
    refetchInterval: 4000,
  })

  const saveTemplateMutation = useMutation({
    mutationFn: () => {
      if (!activeSchema) throw new Error('未选择应用类型')
      const errs = validateSchemaParams(activeSchema.parameters_schema, formValues)
      if (Object.keys(errs).length > 0) {
        setFormErrors(errs)
        throw new Error('请先修正表单参数校验错误')
      }
      setFormErrors({})
      const cleanParams = pickAllowedSchemaParams(
        activeSchema.parameters_schema,
        formValues,
      )
      return api.createTemplate({
        name: draftName.trim() || `${KIND_LABELS[activeSchema.kind]} 草稿`,
        kind: activeSchema.kind,
        parameters: cleanParams,
        plugin: null,
      })
    },
    onSuccess: (created) => {
      setDraftName('')
      setDeploySelection({ templateId: created.id })
      void queryClient.invalidateQueries({ queryKey: queryKeys.templates })
      toast.success(`已保存为模板「${created.name}」`)
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '保存模板失败'),
  })

  const deployMutation = useMutation({
    mutationFn: async () => {
      if (!activeSchema) throw new Error('请选择应用')
      if (!activeSchema.deployable) {
        throw new Error('该应用类型当前仅支持保存草稿，尚不可部署')
      }
      if (!selectedSessionId) throw new Error('请先选择运行中的 pilot 实例')
      let tplId = selectedTemplateId
      if (!tplId) {
        const errs = validateSchemaParams(activeSchema.parameters_schema, formValues)
        if (Object.keys(errs).length > 0) {
          setFormErrors(errs)
          throw new Error('请先修正表单参数校验错误')
        }
        const created = await api.createTemplate({
          name: draftName.trim() || `${KIND_LABELS[activeSchema.kind]} 默认部署`,
          kind: activeSchema.kind,
          parameters: pickAllowedSchemaParams(activeSchema.parameters_schema, formValues),
          plugin: null,
        })
        tplId = created.id
        void queryClient.invalidateQueries({ queryKey: queryKeys.templates })
      }
      return api.createDeployment({
        session_id: selectedSessionId,
        template_id: tplId,
      })
    },
    onSuccess: (dep) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.deployments })
      void queryClient.invalidateQueries({ queryKey: queryKeys.lastDeployment })
      toast.success(`已发起部署：${dep.configuration.name}`)
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '发起部署失败'),
  })

  const cancelMutation = useMutation({
    mutationFn: (id: string) => api.cancelDeployment(id, generateIdempotencyKey()),
    onSuccess: () => {
      setCancelDialogOpen(false)
      void queryClient.invalidateQueries({ queryKey: queryKeys.deployments })
      void queryClient.invalidateQueries({ queryKey: queryKeys.lastDeployment })
      void queryClient.invalidateQueries({ queryKey: queryKeys.sessions })
      toast.info('部署已取消；关联运行实例仍处于运行状态')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '取消部署失败'),
  })

  const redeployMutation = useMutation({
    mutationFn: (id: string) => api.redeploy(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.deployments })
      void queryClient.invalidateQueries({ queryKey: queryKeys.lastDeployment })
      toast.success('已按记录配置重新发起部署')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '重新部署失败'),
  })

  if (schemasLoading) return <PageLoadingSkeleton cards={3} />
  if (schemasError || !schemasPage || !activeSchema) {
    return <ErrorState onRetry={() => void refetchSchemas()} />
  }

  const isMockProvider = health?.provider === 'mock'
  const stages = currentDeployment?.stages ?? []
  const errorText = currentDeployment ? formatDeploymentError(currentDeployment.error) : null

  return (
    <div className="space-y-4">
      {isMockProvider ? (
        <div className="flex items-center gap-2 rounded-md border border-status-warn/30 bg-status-warn-bg px-3.5 py-2 text-xs text-status-warn">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          <span>
            当前为 <strong>仅模拟模式 (simulation_only)</strong>：clean、ComfyUI、llama.cpp 与 Jupyter 均执行后台模拟阶段推进，不会下载真实模型或启动真实公网服务；MiniMax H3 仅支持保存草稿。
          </span>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Left 5 cols: Built-in Plugin Schema Catalog */}
        <div className="xl:col-span-5">
          <Panel>
            <PanelHeader
              title="应用类型与插件 Schema"
              description="按后端 deployable / can_save 标志动态控制；模拟模式下仅作流程验证"
            />
            <PanelBody className="space-y-2">
              {schemas.map((schema) => {
                const isSelected = schema.kind === activeSchema.kind
                return (
                  <button
                    key={schema.kind}
                    type="button"
                    onClick={() => {
                      setSelectedKind(schema.kind)
                      setFormErrors({})
                    }}
                    className={cn(
                      'w-full rounded-md border p-3 text-left transition-colors cursor-pointer',
                      isSelected
                        ? 'border-accent bg-accent-muted/35'
                        : 'border-border-subtle bg-bg-subtle/30 hover:border-border-default',
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-text-primary">
                        {KIND_LABELS[schema.kind]}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <Badge tone="neutral">{schema.source}</Badge>
                        {schema.deployable ? (
                          <Badge tone="active">
                            {isMockProvider ? '仅模拟可部署' : '可部署'}
                          </Badge>
                        ) : (
                          <Badge tone="warn">仅保存草稿</Badge>
                        )}
                      </div>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-text-tertiary">
                      <span className="mono-num">
                        参数项：{Object.keys(schema.parameters_schema.properties ?? {}).length}
                      </span>
                      {schema.needs.length > 0 ? (
                        <span className="inline-flex items-center gap-1 text-status-warn">
                          <KeyRound className="h-3 w-3" />
                          需服务端凭据：{schema.needs.join(', ')}
                        </span>
                      ) : null}
                    </div>
                  </button>
                )
              })}
            </PanelBody>
          </Panel>
        </div>

        {/* Right 7 cols: Form + Plan Preview + Deploy */}
        <div className="space-y-4 xl:col-span-7">
          <Panel>
            <PanelHeader
              title={`参数配置 · ${KIND_LABELS[activeSchema.kind]}`}
              description="依据 JSON Schema 2020-12 动态渲染并校验，不含密钥或未知字段"
            />
            <PanelBody className="space-y-4">
              {!activeSchema.deployable ? (
                <div className="flex items-start gap-2 rounded-md border border-status-warn/30 bg-status-warn-bg px-3 py-2 text-xs text-status-warn">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>
                    <strong className="font-mono">{activeSchema.kind}</strong> 当前标记为{' '}
                    <code className="font-mono">deployable=false</code>：仅支持校验并保存为模板草稿，不可执行部署。
                  </span>
                </div>
              ) : null}

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <Label htmlFor="dep-session">目标运行实例（仅 pilot 实例）</Label>
                  {activePilotSessions.length === 0 ? (
                    <div className="flex items-center justify-between rounded-md border border-status-warn/30 bg-status-warn-bg px-3 py-2 text-xs text-status-warn">
                      <span>无可用 pilot 实例</span>
                      <Button asChild variant="outline" size="sm">
                        <Link to="/scheduler">去申请</Link>
                      </Button>
                    </div>
                  ) : (
                    <SelectField
                      id="dep-session"
                      value={selectedSessionId}
                      onChange={(e) => setDeploySelection({ sessionId: e.target.value })}
                    >
                      {activePilotSessions.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.id} ({s.gpu ?? '未知'} · {s.status})
                        </option>
                      ))}
                    </SelectField>
                  )}
                </div>

                <div>
                  <Label htmlFor="dep-saved-tpl">已保存模板（用于计划预览与部署）</Label>
                  <SelectField
                    id="dep-saved-tpl"
                    value={selectedTemplateId}
                    onChange={(e) => setDeploySelection({ templateId: e.target.value })}
                  >
                    {matchingTemplates.length === 0 ? (
                      <option value="">暂无同类型模板（可先保存草稿）</option>
                    ) : (
                      matchingTemplates.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name}
                        </option>
                      ))
                    )}
                  </SelectField>
                </div>
              </div>

              <div>
                <Label htmlFor="dep-draft-name">新模板名称（保存草稿时使用）</Label>
                <Input
                  id="dep-draft-name"
                  placeholder={`例如：${KIND_LABELS[activeSchema.kind]} 生产配置`}
                  value={draftName}
                  onChange={(e) => setDraftName(e.target.value)}
                />
              </div>

              <SchemaForm
                schema={activeSchema.parameters_schema}
                values={formValues}
                errors={formErrors}
                idPrefix={`deploy-${activeSchema.kind}`}
                onChange={(next) => {
                  setParamOverridesByKind((prev) => ({
                    ...prev,
                    [activeSchema.kind]: next,
                  }))
                  setFormErrors({})
                }}
              />

              {/* Template Plan Preview (GET /api/v1/templates/{id}/plan) */}
              {templatePlan ? (
                <div className="rounded-md border border-border-default bg-bg-inset p-3.5 text-xs space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 font-semibold text-text-primary">
                      <FileCode2 className="h-3.5 w-3.5 text-accent" />
                      <span>部署计划预览 (Plan)</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {templatePlan.simulation_only ? (
                        <Badge tone="warn">仅模拟预览 (simulation_only)</Badge>
                      ) : null}
                      <Badge tone={templatePlan.deployable ? 'active' : 'danger'}>
                        {templatePlan.deployable ? '可执行' : '已阻断'}
                      </Badge>
                    </div>
                  </div>

                  {templatePlan.blockers.length > 0 ? (
                    <div className="rounded border border-status-danger/30 bg-status-danger-bg px-2.5 py-1.5 text-status-danger">
                      阻断原因：{templatePlan.blockers.join(', ')}
                    </div>
                  ) : null}

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <div>
                      <div className="text-[10px] text-text-tertiary">
                        预期路径 (required_files · 仅声明，非已检测)
                      </div>
                      <div className="mono-num mt-1 text-text-secondary break-all">
                        {templatePlan.required_files.length > 0
                          ? templatePlan.required_files.join(', ')
                          : '无'}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] text-text-tertiary">
                        回环服务目标 (services · 仅文本，无公网入口)
                      </div>
                      <div className="mono-num mt-1 text-text-primary">
                        {templatePlan.services.length > 0
                          ? templatePlan.services.join(', ')
                          : '无'}
                      </div>
                    </div>
                  </div>

                  {templatePlan.skipped_stages.length > 0 ? (
                    <div className="text-[11px] text-text-tertiary">
                      预计跳过阶段：
                      {templatePlan.skipped_stages
                        .map((s) => STAGE_LABELS[s] ?? s)
                        .join('、')}
                    </div>
                  ) : null}
                </div>
              ) : null}

              <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border-subtle pt-3">
                <Button
                  variant="secondary"
                  size="md"
                  disabled={!activeSchema.can_save}
                  loading={saveTemplateMutation.isPending}
                  onClick={() => saveTemplateMutation.mutate()}
                >
                  <Save className="h-3.5 w-3.5" />
                  保存为模板草稿
                </Button>
                <Button
                  variant="primary"
                  size="md"
                  disabled={!activeSchema.deployable || !selectedSessionId}
                  loading={deployMutation.isPending}
                  onClick={() => deployMutation.mutate()}
                >
                  <Rocket className="h-3.5 w-3.5" />
                  {activeSchema.deployable
                    ? isMockProvider
                      ? '开始模拟部署'
                      : '开始部署'
                    : '当前不可部署'}
                </Button>
              </div>
            </PanelBody>
          </Panel>
        </div>
      </div>

      {/* 7-Stage Deployment Progress & Logs */}
      <Panel>
        <PanelHeader
          title="部署分阶段进度与实时日志"
          description="按 Deployment.stages 返回顺序展示；skipped 不视为已执行，取消部署不会停止运行实例"
          action={
            currentDeployment ? (
              <div className="flex items-center gap-2">
                {isDeploymentActive ? (
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => setCancelDialogOpen(true)}
                  >
                    <Square className="h-3 w-3" />
                    取消部署
                  </Button>
                ) : null}
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={
                    isDeploymentActive ||
                    currentDeployment.configuration.kind === 'minimax_h3'
                  }
                  loading={redeployMutation.isPending}
                  onClick={() => redeployMutation.mutate(currentDeployment.id)}
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  使用同配置重部署
                </Button>
              </div>
            ) : null
          }
        />
        <PanelBody>
          {!currentDeployment ? (
            <EmptyState
              title="暂无部署记录"
              description="发起部署后，此处将展示 7 阶段执行快照与实时日志。"
            />
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-subtle bg-bg-subtle/40 px-3.5 py-2.5 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-text-primary">
                    {currentDeployment.configuration.name}
                  </span>
                  <Badge tone="neutral">
                    {KIND_LABELS[currentDeployment.configuration.kind]}
                  </Badge>
                  <span className="mono-num text-text-tertiary">
                    实例 {currentDeployment.session_id} ·{' '}
                    {formatDateTime(currentDeployment.created_at)}
                  </span>
                </div>
                <Badge
                  tone={DEPLOY_STATUS_BADGE[currentDeployment.status].tone}
                  dot
                >
                  {DEPLOY_STATUS_BADGE[currentDeployment.status].label}
                </Badge>
              </div>

              {stages.length === 0 ? (
                <div className="rounded-md border border-dashed border-border-default px-3.5 py-3 text-xs text-text-tertiary">
                  历史部署快照未包含分阶段数据（stages 为空），以整体状态「
                  {DEPLOY_STATUS_BADGE[currentDeployment.status].label}」为准。
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
                  {stages.map((stage, idx) => (
                    <div
                      key={stage.name}
                      className={cn(
                        'rounded-md border px-2.5 py-2.5 text-xs',
                        stage.status === 'running'
                          ? 'border-accent bg-accent-muted/35'
                          : stage.status === 'succeeded'
                            ? 'border-border-default bg-bg-subtle/70'
                            : stage.status === 'failed'
                              ? 'border-status-danger/40 bg-status-danger-bg'
                              : stage.status === 'skipped'
                                ? 'border-dashed border-border-subtle bg-bg-inset/40 opacity-70'
                                : 'border-border-subtle bg-bg-inset/40 opacity-65',
                      )}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="mono-num text-[10px] text-text-tertiary">
                          0{idx + 1}
                        </span>
                        {stage.status === 'succeeded' ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-accent" />
                        ) : stage.status === 'running' ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
                        ) : stage.status === 'failed' ? (
                          <XCircle className="h-3.5 w-3.5 text-status-danger" />
                        ) : stage.status === 'skipped' ? (
                          <MinusCircle className="h-3.5 w-3.5 text-text-tertiary" />
                        ) : stage.status === 'cancelled' ? (
                          <Ban className="h-3.5 w-3.5 text-status-warn" />
                        ) : (
                          <Circle className="h-3.5 w-3.5 text-text-tertiary" />
                        )}
                      </div>
                      <div className="mt-1.5 font-medium text-text-primary">
                        {STAGE_LABELS[stage.name] ?? stage.name}
                      </div>
                      <div className="mt-0.5 text-[10px] text-text-tertiary">
                        {STAGE_STATUS_TEXT[stage.status]}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {errorText ? (
                <div className="rounded-md border border-status-danger/30 bg-status-danger-bg px-3 py-2 text-xs text-status-danger">
                  {errorText}
                </div>
              ) : null}

              <LogViewer
                logs={deployLogsPage?.items ?? []}
                title={`部署日志 · ${currentDeployment.id}`}
                maxHeightClass="max-h-56"
              />
            </div>
          )}
        </PanelBody>
      </Panel>

      <ConfirmDialog
        open={cancelDialogOpen}
        onOpenChange={setCancelDialogOpen}
        title="取消当前部署任务"
        description="将调用 POST /api/v1/deployments/{id}/cancel（携带 Idempotency-Key）终止本次部署流程。"
        warningNote="注意：取消部署后，当前关联的 GPU 运行实例仍保持运行状态且继续计费；如需释放 GPU，请前往「运行实例」页面手动停止实例。"
        confirmLabel="确认取消部署"
        destructive
        loading={cancelMutation.isPending}
        onConfirm={() => {
          if (currentDeployment) cancelMutation.mutate(currentDeployment.id)
        }}
      />
    </div>
  )
}
