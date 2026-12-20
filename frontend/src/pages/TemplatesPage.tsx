import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Copy,
  Download,
  Edit3,
  Plus,
  Rocket,
  Star,
  Trash2,
  Upload,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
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
import { Dialog, DialogContent } from '@/components/ui/Dialog'
import { Input, Label, SelectField, Textarea } from '@/components/ui/Input'
import { EmptyState, ErrorState, PageLoadingSkeleton } from '@/components/ui/StateViews'
import { downloadFile, formatDateTime } from '@/lib/utils'
import { sanitizeNonSensitiveParams, useDraftStore } from '@/stores/draftStore'
import type { Kind, ScalarParamValue, Template, TemplateInput } from '@/types/api'

const KIND_LABELS: Record<Kind, string> = {
  clean: '纯净 GPU (clean)',
  comfyui: 'ComfyUI (comfyui)',
  minimax_h3: 'MiniMax H3 (minimax_h3)',
  llama_cpp: 'llama.cpp (llama_cpp)',
  jupyter: 'Jupyter (jupyter)',
  plugin: '自定义插件 (plugin)',
}

interface EditorState {
  id?: string
  name: string
  kind: Kind
  params: Record<string, ScalarParamValue>
  rawJson: string
}

const EMPTY_EDITOR: EditorState = {
  name: '',
  kind: 'clean',
  params: {},
  rawJson: '{}',
}

export function TemplatesPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const updateSchedulerDraft = useDraftStore((s) => s.updateSchedulerDraft)
  const setDeploySelection = useDraftStore((s) => s.setDeploySelection)

  const [editorOpen, setEditorOpen] = React.useState(false)
  const [editor, setEditor] = React.useState<EditorState>(EMPTY_EDITOR)
  const [formErrors, setFormErrors] = React.useState<Record<string, string>>({})
  const [deleteTarget, setDeleteTarget] = React.useState<Template | null>(null)
  const fileInputRef = React.useRef<HTMLInputElement>(null)

  const { data: page, isLoading, isError, refetch } = useQuery({
    queryKey: queryKeys.templates,
    queryFn: () => api.getTemplates(),
  })

  const { data: schemasPage } = useQuery({
    queryKey: queryKeys.pluginSchemas(),
    queryFn: () => api.getPluginSchemas(),
  })

  const schemaByKind = React.useMemo(
    () => new Map((schemasPage?.items ?? []).map((s) => [s.kind, s])),
    [schemasPage],
  )

  const saveMutation = useMutation({
    mutationFn: (payload: { id?: string; input: TemplateInput }) =>
      payload.id
        ? api.updateTemplate(payload.id, payload.input)
        : api.createTemplate(payload.input),
    onSuccess: () => {
      toast.success(editor.id ? '模板已更新' : '新模板已创建')
      setEditorOpen(false)
      void queryClient.invalidateQueries({ queryKey: queryKeys.templates })
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : '保存模板失败'),
  })

  const copyMutation = useMutation({
    mutationFn: (id: string) => api.copyTemplate(id),
    onSuccess: () => {
      toast.success('已复制模板')
      void queryClient.invalidateQueries({ queryKey: queryKeys.templates })
    },
  })

  const defaultMutation = useMutation({
    mutationFn: (id: string) => api.setDefaultTemplate(id),
    onSuccess: () => {
      toast.success('已设为默认模板')
      void queryClient.invalidateQueries({ queryKey: queryKeys.templates })
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteTemplate(id),
    onSuccess: () => {
      toast.info('模板已删除')
      setDeleteTarget(null)
      void queryClient.invalidateQueries({ queryKey: queryKeys.templates })
    },
  })

  const handleExportSingle = async (tpl: Template) => {
    try {
      const exported = await api.exportTemplate(tpl.id)
      downloadFile(
        `template-${tpl.id}.json`,
        JSON.stringify(exported, null, 2),
        'application/json',
      )
      toast.success(`已导出模板「${tpl.name}」（TemplateInput，不含 ID 与凭据）`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '导出失败')
    }
  }

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      const parsed = JSON.parse(await file.text()) as Partial<TemplateInput>
      if (!parsed.name || !parsed.kind) {
        toast.warning('JSON 缺少 name 或 kind 字段')
        return
      }
      await api.importTemplate({
        name: parsed.name,
        kind: parsed.kind,
        parameters: sanitizeNonSensitiveParams(
          (parsed.parameters ?? {}) as Record<string, ScalarParamValue>,
        ),
        plugin: parsed.plugin ?? null,
      })
      toast.success(`已导入模板「${parsed.name}」`)
      void queryClient.invalidateQueries({ queryKey: queryKeys.templates })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '导入失败：JSON 格式无效')
    } finally {
      e.target.value = ''
    }
  }

  const handleUseTemplate = (tpl: Template) => {
    updateSchedulerDraft({ templateId: tpl.id })
    setDeploySelection({ templateId: tpl.id })
    toast.success(`已绑定模板「${tpl.name}」`)
    navigate('/deploy')
  }

  if (isLoading) return <PageLoadingSkeleton cards={3} />
  if (isError || !page) return <ErrorState onRetry={() => void refetch()} />

  const templates = page.items
  const activeEditorSchema = schemaByKind.get(editor.kind)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border-subtle bg-bg-surface px-4 py-3">
        <div className="text-xs text-text-secondary">
          支持按后端插件 Schema 编辑内置模板草稿；导入导出严格使用 <code className="font-mono">TemplateInput</code>，不含 ID、默认值标记、密钥或信任状态。
        </div>
        <div className="flex items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept="application/json"
            className="hidden"
            onChange={(e) => void handleImportFile(e)}
          />
          <Button
            variant="secondary"
            size="sm"
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload className="h-3.5 w-3.5" />
            导入 JSON
          </Button>
          <Button
            variant="primary"
            size="sm"
            onClick={() => {
              setEditor(EMPTY_EDITOR)
              setFormErrors({})
              setEditorOpen(true)
            }}
          >
            <Plus className="h-3.5 w-3.5" />
            新建模板
          </Button>
        </div>
      </div>

      {templates.length === 0 ? (
        <EmptyState
          title="尚未创建部署模板"
          description="创建模板以复用非敏感标量参数，并支持在 GPU 调度成功后自动部署。"
          action={
            <Button
              variant="primary"
              size="sm"
              onClick={() => {
                setEditor(EMPTY_EDITOR)
                setFormErrors({})
                setEditorOpen(true)
              }}
            >
              新建模板
            </Button>
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {templates.map((tpl) => {
            const schema = schemaByKind.get(tpl.kind)
            return (
              <Panel
                key={tpl.id}
                className={tpl.is_default ? 'border-accent-border' : undefined}
              >
                <PanelHeader
                  title={
                    <div className="flex flex-wrap items-center gap-2">
                      <span>{tpl.name}</span>
                      {tpl.is_default ? <Badge tone="active">默认模板</Badge> : null}
                      {schema && !schema.deployable ? (
                        <Badge tone="warn">草稿</Badge>
                      ) : null}
                    </div>
                  }
                  description={`类型：${KIND_LABELS[tpl.kind]} · 更新于 ${formatDateTime(tpl.updated_at)}`}
                  action={
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => handleUseTemplate(tpl)}
                    >
                      <Rocket className="h-3.5 w-3.5" />
                      去部署
                    </Button>
                  }
                />
                <PanelBody className="space-y-3">
                  <div className="rounded-md border border-border-subtle bg-bg-inset px-3 py-2 font-mono text-[11px] text-text-secondary overflow-x-auto">
                    {Object.keys(tpl.parameters).length === 0
                      ? '{}'
                      : JSON.stringify(tpl.parameters)}
                  </div>
                  <div className="flex flex-wrap items-center justify-end gap-1 border-t border-border-subtle pt-2.5">
                    {!tpl.is_default ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => defaultMutation.mutate(tpl.id)}
                      >
                        <Star className="h-3.5 w-3.5" />
                        设为默认
                      </Button>
                    ) : null}
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        const s = schemaByKind.get(tpl.kind)
                        setEditor({
                          id: tpl.id,
                          name: tpl.name,
                          kind: tpl.kind,
                          params: s
                            ? getSchemaDefaults(s.parameters_schema, tpl.parameters)
                            : tpl.parameters,
                          rawJson: JSON.stringify(tpl.parameters, null, 2),
                        })
                        setFormErrors({})
                        setEditorOpen(true)
                      }}
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                      编辑
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => copyMutation.mutate(tpl.id)}
                    >
                      <Copy className="h-3.5 w-3.5" />
                      复制
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => void handleExportSingle(tpl)}
                    >
                      <Download className="h-3.5 w-3.5" />
                      导出
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-status-danger hover:text-status-danger"
                      onClick={() => setDeleteTarget(tpl)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      删除
                    </Button>
                  </div>
                </PanelBody>
              </Panel>
            )
          })}
        </div>
      )}

      {/* Schema-Driven Template Editor Dialog */}
      <Dialog open={editorOpen} onOpenChange={setEditorOpen}>
        <DialogContent
          title={editor.id ? '编辑部署模板' : '新建部署模板'}
          description="内置应用按后端 JSON Schema 校验并渲染；仅提交非敏感标量参数"
        >
          <form
            className="space-y-3.5"
            onSubmit={(e) => {
              e.preventDefault()
              if (!editor.name.trim()) {
                toast.warning('请输入模板名称')
                return
              }
              if (activeEditorSchema) {
                const errs = validateSchemaParams(
                  activeEditorSchema.parameters_schema,
                  editor.params,
                )
                if (Object.keys(errs).length > 0) {
                  setFormErrors(errs)
                  return
                }
                const cleanParams = pickAllowedSchemaParams(
                  activeEditorSchema.parameters_schema,
                  editor.params,
                )
                saveMutation.mutate({
                  id: editor.id,
                  input: {
                    name: editor.name.trim(),
                    kind: editor.kind,
                    parameters: cleanParams,
                    plugin: null,
                  },
                })
                return
              }
              try {
                const parsed = JSON.parse(editor.rawJson || '{}') as Record<
                  string,
                  ScalarParamValue
                >
                saveMutation.mutate({
                  id: editor.id,
                  input: {
                    name: editor.name.trim(),
                    kind: editor.kind,
                    parameters: sanitizeNonSensitiveParams(parsed),
                    plugin: null,
                  },
                })
              } catch {
                toast.error('参数 JSON 格式无效')
              }
            }}
          >
            <div>
              <Label htmlFor="tpl-name">模板名称</Label>
              <Input
                id="tpl-name"
                required
                value={editor.name}
                onChange={(e) => setEditor({ ...editor, name: e.target.value })}
              />
            </div>
            <div>
              <Label htmlFor="tpl-kind">应用类型 (Kind)</Label>
              <SelectField
                id="tpl-kind"
                value={editor.kind}
                onChange={(e) => {
                  const nextKind = e.target.value as Kind
                  const s = schemaByKind.get(nextKind)
                  setEditor({
                    ...editor,
                    kind: nextKind,
                    params: s ? getSchemaDefaults(s.parameters_schema) : {},
                  })
                  setFormErrors({})
                }}
              >
                {(Object.keys(KIND_LABELS) as Kind[]).map((k) => (
                  <option key={k} value={k}>
                    {KIND_LABELS[k]}
                  </option>
                ))}
              </SelectField>
            </div>

            {activeEditorSchema ? (
              <SchemaForm
                schema={activeEditorSchema.parameters_schema}
                values={editor.params}
                errors={formErrors}
                idPrefix="tpl-editor"
                onChange={(next) => {
                  setEditor({ ...editor, params: next })
                  setFormErrors({})
                }}
              />
            ) : (
              <div>
                <Label htmlFor="tpl-params">非敏感参数 JSON</Label>
                <Textarea
                  id="tpl-params"
                  className="font-mono text-xs min-h-[110px]"
                  value={editor.rawJson}
                  onChange={(e) => setEditor({ ...editor, rawJson: e.target.value })}
                />
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="secondary"
                onClick={() => setEditorOpen(false)}
              >
                取消
              </Button>
              <Button type="submit" variant="primary" loading={saveMutation.isPending}>
                保存
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null)
        }}
        title={`删除模板「${deleteTarget?.name ?? ''}」`}
        description="删除后无法恢复，但已执行的部署记录不受影响。"
        confirmLabel="确认删除"
        destructive
        loading={deleteMutation.isPending}
        onConfirm={() => {
          if (deleteTarget) deleteMutation.mutate(deleteTarget.id)
        }}
      />
    </div>
  )
}
