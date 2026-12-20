import { IS_MOCK_MODE } from '@/lib/env'
import { ApiError, apiRequest } from './client'
import { mockEngine } from './mock/mockEngine'
import type {
  Account,
  Ack,
  AnalyticsGroupBy,
  AttemptRecord,
  AuthSessionStatus,
  Bucket,
  Dashboard,
  DeployRequest,
  Deployment,
  DeploymentPlan,
  ExtendRequest,
  Gpu,
  Hardware,
  Health,
  HistoryItem,
  Kind,
  Log,
  Metrics,
  OAuthExchangeRequest,
  OAuthStartResponse,
  Page,
  PasskeySummary,
  PluginSchema,
  Preflight,
  ScheduleRequest,
  Session,
  Settings,
  Task,
  Telegram,
  Template,
  TemplateInput,
  ToggleRequest,
  WebAuthnOptionsJson,
} from '@/types/api'

export const queryKeys = {
  authSession: ['auth-session'] as const,
  passkeys: ['auth-passkeys'] as const,
  health: ['system-health'] as const,
  dashboard: ['dashboard'] as const,
  accounts: ['accounts'] as const,
  gpus: (accountId?: string) => ['gpus', accountId ?? 'all'] as const,
  tasks: ['scheduler-tasks'] as const,
  taskLogs: (id: string) => ['scheduler-task-logs', id] as const,
  taskAttempts: (id: string, limit = 20, offset = 0) =>
    ['scheduler-task-attempts', id, limit, offset] as const,
  sessions: ['sessions'] as const,
  sessionMetrics: (id: string) => ['session-metrics', id] as const,
  sessionLogs: (id: string) => ['session-logs', id] as const,
  pluginSchemas: (kind?: Kind) => ['plugin-schemas', kind ?? 'all'] as const,
  templates: ['templates'] as const,
  templatePlan: (id: string) => ['template-plan', id] as const,
  deployments: ['deployments'] as const,
  lastDeployment: ['deployments-last'] as const,
  deploymentLogs: (id: string) => ['deployment-logs', id] as const,
  history: (params: Record<string, unknown>) => ['history', params] as const,
  analytics: (
    groupBy: AnalyticsGroupBy,
    from?: string,
    to?: string,
    extra?: { metric?: string; timezone?: string; gpu?: Gpu },
  ) =>
    [
      'analytics',
      groupBy,
      from ?? '',
      to ?? '',
      extra?.metric ?? '',
      extra?.timezone ?? '',
      extra?.gpu ?? '',
    ] as const,
  telegram: ['telegram'] as const,
  settings: ['settings'] as const,
}

export const api = {
  getAuthSession(): Promise<AuthSessionStatus> {
    if (IS_MOCK_MODE) return mockEngine.getAuthSession()
    return apiRequest<AuthSessionStatus>('/auth/session')
  },

  loginWithToken(token: string): Promise<AuthSessionStatus> {
    if (IS_MOCK_MODE) return mockEngine.loginWithToken(token)
    return apiRequest<AuthSessionStatus>('/auth/session/login', {
      method: 'POST',
      body: { token },
    })
  },

  logoutSession(): Promise<Ack> {
    if (IS_MOCK_MODE) return mockEngine.logoutSession()
    return apiRequest<Ack>('/auth/session/logout', { method: 'POST' })
  },

  getPasskeyLoginOptions(): Promise<WebAuthnOptionsJson> {
    if (IS_MOCK_MODE) return mockEngine.getPasskeyLoginOptions()
    return apiRequest<WebAuthnOptionsJson>('/auth/passkey/login/options', {
      method: 'POST',
    })
  },

  verifyPasskeyLogin(credential: Record<string, unknown>): Promise<AuthSessionStatus> {
    if (IS_MOCK_MODE) return mockEngine.verifyPasskeyLogin(credential)
    return apiRequest<AuthSessionStatus>('/auth/passkey/login/verify', {
      method: 'POST',
      body: { credential },
    })
  },

  getPasskeyRegisterOptions(): Promise<WebAuthnOptionsJson> {
    if (IS_MOCK_MODE) return mockEngine.getPasskeyRegisterOptions()
    return apiRequest<WebAuthnOptionsJson>('/auth/passkey/register/options', {
      method: 'POST',
    })
  },

  verifyPasskeyRegister(
    credential: Record<string, unknown>,
    label: string,
  ): Promise<PasskeySummary> {
    if (IS_MOCK_MODE) return mockEngine.verifyPasskeyRegister(credential, label)
    return apiRequest<PasskeySummary>('/auth/passkey/register/verify', {
      method: 'POST',
      body: { credential, label },
    })
  },

  getPasskeys(): Promise<Page<PasskeySummary>> {
    if (IS_MOCK_MODE) return mockEngine.getPasskeys()
    return apiRequest<Page<PasskeySummary>>('/auth/passkeys')
  },

  deletePasskey(id: string): Promise<Ack> {
    if (IS_MOCK_MODE) return mockEngine.deletePasskey(id)
    return apiRequest<Ack>(`/auth/passkeys/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    })
  },

  getHealth(): Promise<Health> {
    if (IS_MOCK_MODE) return mockEngine.getHealth()
    return apiRequest<Health>('/system/health')
  },

  getDashboard(): Promise<Dashboard> {
    if (IS_MOCK_MODE) return mockEngine.getDashboard()
    return apiRequest<Dashboard>('/dashboard')
  },

  getAccounts(limit = 20, offset = 0): Promise<Page<Account>> {
    if (IS_MOCK_MODE) return mockEngine.getAccounts()
    return apiRequest<Page<Account>>('/accounts', { query: { limit, offset } })
  },

  startGoogleOAuth(): Promise<OAuthStartResponse> {
    if (IS_MOCK_MODE) return mockEngine.startGoogleOAuth()
    return apiRequest<OAuthStartResponse>('/auth/google/start', { method: 'POST' })
  },

  completeGoogleOAuth(body: OAuthExchangeRequest): Promise<Account> {
    if (IS_MOCK_MODE) return mockEngine.completeGoogleOAuth(body)
    return apiRequest<Account>('/auth/google/complete', { method: 'POST', body })
  },

  logoutAccount(id: string): Promise<Ack> {
    if (IS_MOCK_MODE) return mockEngine.logoutAccount(id)
    return apiRequest<Ack>(`/accounts/${id}/logout`, { method: 'POST' })
  },

  getGpus(accountId?: string): Promise<Page<Hardware>> {
    if (IS_MOCK_MODE) return mockEngine.getGpus()
    return apiRequest<Page<Hardware>>('/gpus', {
      query: { account_id: accountId },
    })
  },

  getPluginSchemas(params?: {
    kind?: Kind
    limit?: number
    offset?: number
  }): Promise<Page<PluginSchema>> {
    if (IS_MOCK_MODE) return mockEngine.getPluginSchemas(params?.kind)
    return apiRequest<Page<PluginSchema>>('/plugins/schemas', {
      query: {
        kind: params?.kind,
        limit: params?.limit,
        offset: params?.offset,
      },
    })
  },

  getTasks(limit = 20, offset = 0): Promise<Page<Task>> {
    if (IS_MOCK_MODE) return mockEngine.getTasks()
    return apiRequest<Page<Task>>('/scheduler/tasks', { query: { limit, offset } })
  },

  getTaskLogs(id: string, limit = 100): Promise<Page<Log>> {
    if (IS_MOCK_MODE) return mockEngine.getTaskLogs(id)
    return apiRequest<Page<Log>>(`/scheduler/tasks/${id}/logs`, { query: { limit } })
  },

  createTask(body: ScheduleRequest, idempotencyKey?: string): Promise<Task> {
    if (IS_MOCK_MODE) return mockEngine.createTask(body)
    return apiRequest<Task>('/scheduler/tasks', {
      method: 'POST',
      body,
      idempotencyKey,
    })
  },

  /**
   * Read-only preflight check. Must use a separate Idempotency-Key from task submission.
   * Never creates a task or reserves a GPU.
   */
  preflightScheduler(body: ScheduleRequest, idempotencyKey?: string): Promise<Preflight> {
    if (IS_MOCK_MODE) return mockEngine.preflightScheduler(body)
    return apiRequest<Preflight>('/scheduler/preflight', {
      method: 'POST',
      body,
      idempotencyKey,
    })
  },

  getTaskAttempts(id: string, limit = 20, offset = 0): Promise<Page<AttemptRecord>> {
    if (IS_MOCK_MODE) return mockEngine.getTaskAttempts(id, limit, offset)
    return apiRequest<Page<AttemptRecord>>(`/scheduler/tasks/${id}/attempts`, {
      query: { limit, offset },
    })
  },

  pauseTask(id: string): Promise<Task> {
    if (IS_MOCK_MODE) return mockEngine.pauseTask(id)
    return apiRequest<Task>(`/scheduler/tasks/${id}/pause`, { method: 'POST' })
  },

  resumeTask(id: string): Promise<Task> {
    if (IS_MOCK_MODE) return mockEngine.resumeTask(id)
    return apiRequest<Task>(`/scheduler/tasks/${id}/resume`, { method: 'POST' })
  },

  cancelTask(id: string): Promise<Task> {
    if (IS_MOCK_MODE) return mockEngine.cancelTask(id)
    return apiRequest<Task>(`/scheduler/tasks/${id}/cancel`, { method: 'POST' })
  },

  getSessions(limit = 20, offset = 0): Promise<Page<Session>> {
    if (IS_MOCK_MODE) return mockEngine.getSessions()
    return apiRequest<Page<Session>>('/sessions', { query: { limit, offset } })
  },

  getSessionMetrics(id: string): Promise<Metrics> {
    if (IS_MOCK_MODE) return mockEngine.getSessionMetrics(id)
    return apiRequest<Metrics>(`/sessions/${id}/metrics`)
  },

  getSessionLogs(id: string, limit = 100): Promise<Page<Log>> {
    if (IS_MOCK_MODE) return mockEngine.getSessionLogs(id)
    return apiRequest<Page<Log>>(`/sessions/${id}/logs`, { query: { limit } })
  },

  claimSession(id: string): Promise<Session> {
    if (IS_MOCK_MODE) return mockEngine.claimSession(id)
    return apiRequest<Session>(`/sessions/${id}/claim`, { method: 'POST' })
  },

  extendSession(id: string, body: ExtendRequest): Promise<Session> {
    if (IS_MOCK_MODE) return mockEngine.extendSession(id, body)
    return apiRequest<Session>(`/sessions/${id}/extend`, { method: 'POST', body })
  },

  stopSession(id: string): Promise<Session> {
    if (IS_MOCK_MODE) return mockEngine.stopSession(id)
    return apiRequest<Session>(`/sessions/${id}/stop`, { method: 'POST' })
  },

  getTemplates(limit = 50, offset = 0): Promise<Page<Template>> {
    if (IS_MOCK_MODE) return mockEngine.getTemplates()
    return apiRequest<Page<Template>>('/templates', { query: { limit, offset } })
  },

  createTemplate(body: TemplateInput): Promise<Template> {
    if (IS_MOCK_MODE) return mockEngine.createTemplate(body)
    return apiRequest<Template>('/templates', { method: 'POST', body })
  },

  updateTemplate(id: string, body: TemplateInput): Promise<Template> {
    if (IS_MOCK_MODE) return mockEngine.updateTemplate(id, body)
    return apiRequest<Template>(`/templates/${id}`, { method: 'PUT', body })
  },

  deleteTemplate(id: string): Promise<Ack> {
    if (IS_MOCK_MODE) return mockEngine.deleteTemplate(id)
    return apiRequest<Ack>(`/templates/${id}`, { method: 'DELETE' })
  },

  copyTemplate(id: string): Promise<Template> {
    if (IS_MOCK_MODE) return mockEngine.copyTemplate(id)
    return apiRequest<Template>(`/templates/${id}/copy`, { method: 'POST' })
  },

  setDefaultTemplate(id: string): Promise<Template> {
    if (IS_MOCK_MODE) return mockEngine.setDefaultTemplate(id)
    return apiRequest<Template>(`/templates/${id}/default`, { method: 'POST' })
  },

  exportTemplate(id: string): Promise<TemplateInput> {
    if (IS_MOCK_MODE) return mockEngine.exportTemplate(id)
    return apiRequest<TemplateInput>(`/templates/${id}/export`)
  },

  importTemplate(body: TemplateInput): Promise<Template> {
    if (IS_MOCK_MODE) return mockEngine.importTemplate(body)
    return apiRequest<Template>('/templates/import', { method: 'POST', body })
  },

  getTemplatePlan(id: string): Promise<DeploymentPlan> {
    if (IS_MOCK_MODE) return mockEngine.getTemplatePlan(id)
    return apiRequest<DeploymentPlan>(`/templates/${id}/plan`)
  },

  getDeployments(limit = 20, offset = 0): Promise<Page<Deployment>> {
    if (IS_MOCK_MODE) return mockEngine.getDeployments()
    return apiRequest<Page<Deployment>>('/deployments', { query: { limit, offset } })
  },

  async getLastDeployment(): Promise<Deployment | null> {
    if (IS_MOCK_MODE) return mockEngine.getLastDeployment()
    try {
      return await apiRequest<Deployment>('/deployments/last')
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        return null
      }
      throw err
    }
  },

  getDeploymentLogs(id: string, limit = 100): Promise<Page<Log>> {
    if (IS_MOCK_MODE) return mockEngine.getDeploymentLogs(id)
    return apiRequest<Page<Log>>(`/deployments/${id}/logs`, { query: { limit } })
  },

  createDeployment(body: DeployRequest): Promise<Deployment> {
    if (IS_MOCK_MODE) return mockEngine.createDeployment(body)
    return apiRequest<Deployment>('/deployments', { method: 'POST', body })
  },

  redeploy(id: string): Promise<Deployment> {
    if (IS_MOCK_MODE) return mockEngine.redeploy(id)
    return apiRequest<Deployment>(`/deployments/${id}/redeploy`, { method: 'POST' })
  },

  /**
   * Explicitly triggered ONLY by operator action. No request body; requires Idempotency-Key.
   */
  cancelDeployment(id: string, idempotencyKey?: string): Promise<Deployment> {
    if (IS_MOCK_MODE) return mockEngine.cancelDeployment(id)
    return apiRequest<Deployment>(`/deployments/${id}/cancel`, {
      method: 'POST',
      idempotencyKey,
    })
  },

  getHistory(params: {
    limit?: number
    offset?: number
    from?: string
    to?: string
    gpu?: Gpu
    status?: string
  }): Promise<Page<HistoryItem>> {
    if (IS_MOCK_MODE) return mockEngine.getHistory(params)
    return apiRequest<Page<HistoryItem>>('/history', { query: params })
  },

  getAnalytics(params: {
    group_by: AnalyticsGroupBy
    from?: string
    to?: string
    limit?: number
    offset?: number
    metric?: 'attempts'
    timezone?: string
    gpu?: Gpu
  }): Promise<Page<Bucket>> {
    if (IS_MOCK_MODE) return mockEngine.getAnalytics(params.group_by, params.gpu)
    return apiRequest<Page<Bucket>>('/analytics', { query: params })
  },

  getTelegram(): Promise<Telegram> {
    if (IS_MOCK_MODE) return mockEngine.getTelegram()
    return apiRequest<Telegram>('/telegram')
  },

  updateTelegram(body: ToggleRequest): Promise<Telegram> {
    if (IS_MOCK_MODE) return mockEngine.updateTelegram(body)
    return apiRequest<Telegram>('/telegram', { method: 'PUT', body })
  },

  /**
   * Explicitly triggered ONLY by operator click. Never auto-invoked on page load.
   * Sends no request body and attaches a fresh Idempotency-Key.
   */
  testTelegram(idempotencyKey?: string): Promise<Ack> {
    if (IS_MOCK_MODE) return mockEngine.testTelegram()
    return apiRequest<Ack>('/telegram/test', {
      method: 'POST',
      idempotencyKey,
    })
  },

  getSettings(): Promise<Settings> {
    if (IS_MOCK_MODE) return mockEngine.getSettings()
    return apiRequest<Settings>('/settings')
  },

  updateSettings(body: Settings): Promise<Settings> {
    if (IS_MOCK_MODE) return mockEngine.updateSettings(body)
    return apiRequest<Settings>('/settings', { method: 'PUT', body })
  },
}
