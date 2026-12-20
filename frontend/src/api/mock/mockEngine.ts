import { ApiError } from '@/api/client'
import type {
  Account,
  Ack,
  AnalyticsGroupBy,
  AttemptRecord,
  AuthSessionStatus,
  Bucket,
  CandidateCheck,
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
  WsEventFrame,
} from '@/types/api'
import {
  ANALYTICS_BY_DAY,
  ANALYTICS_BY_GPU,
  ANALYTICS_BY_HOUR,
  ANALYTICS_BY_MONTH,
  ANALYTICS_BY_WEEKDAY_HOUR,
  INITIAL_ACCOUNTS,
  INITIAL_DEPLOYMENTS,
  INITIAL_DEPLOYMENT_LOGS,
  INITIAL_HARDWARE,
  INITIAL_HEALTH,
  INITIAL_HISTORY,
  INITIAL_PLUGIN_SCHEMAS,
  INITIAL_SESSIONS,
  INITIAL_SESSION_LOGS,
  INITIAL_SETTINGS,
  INITIAL_TASKS,
  INITIAL_TASK_LOGS,
  INITIAL_TELEGRAM,
  INITIAL_TEMPLATES,
} from './mockData'

type WsListener = (event: WsEventFrame) => void

function delay(ms = 90): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T
}

class MockEngine {
  private health: Health = clone(INITIAL_HEALTH)
  private accounts: Account[] = clone(INITIAL_ACCOUNTS)
  private hardware: Hardware[] = clone(INITIAL_HARDWARE)
  private settings: Settings = clone(INITIAL_SETTINGS)
  private telegram: Telegram = clone(INITIAL_TELEGRAM)
  private sessions: Session[] = clone(INITIAL_SESSIONS)
  private sessionLogs: Record<string, Log[]> = clone(INITIAL_SESSION_LOGS)
  private templates: Template[] = clone(INITIAL_TEMPLATES)
  private deployments: Deployment[] = clone(INITIAL_DEPLOYMENTS)
  private deploymentLogs: Record<string, Log[]> = clone(INITIAL_DEPLOYMENT_LOGS)
  private tasks: Task[] = clone(INITIAL_TASKS)
  private taskLogs: Record<string, Log[]> = clone(INITIAL_TASK_LOGS)
  private taskAttempts: Record<string, AttemptRecord[]> = {}
  private history: HistoryItem[] = clone(INITIAL_HISTORY)
  private passkeys: PasskeySummary[] = [
    {
      id: 'pk_mock_1password',
      label: '1Password Passkey',
      created_at: new Date(Date.now() - 48 * 3600 * 1000).toISOString(),
      last_used_at: new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
    },
  ]
  private sequence = 100
  private listeners = new Set<WsListener>()
  private timer: ReturnType<typeof setInterval> | null = null

  subscribeWs(listener: WsListener): () => void {
    this.listeners.add(listener)
    this.ensureTicker()
    return () => {
      this.listeners.delete(listener)
      if (this.listeners.size === 0 && this.timer) {
        clearInterval(this.timer)
        this.timer = null
      }
    }
  }

  private emit(type: WsEventFrame['type'], resourceId: string | null, log: Log | null = null) {
    this.sequence += 1
    const frame: WsEventFrame = {
      sequence: this.sequence,
      type,
      at: new Date().toISOString(),
      resource_id: resourceId,
      request_id: null,
      log,
    }
    for (const l of this.listeners) {
      l(frame)
    }
  }

  private ensureTicker() {
    if (this.timer) return
    this.timer = setInterval(() => this.tick(), 1000)
  }

  private tick() {
    const nowIso = new Date().toISOString()

    // Update active pilot sessions
    for (const session of this.sessions) {
      if (session.ownership !== 'pilot' || session.status !== 'active') continue
      if (session.uptime_seconds !== null) {
        session.uptime_seconds += 1
      }
      if (session.rate.cu_per_hour !== null && session.estimated_cu !== null) {
        session.estimated_cu = Number(
          (session.estimated_cu + session.rate.cu_per_hour / 3600).toFixed(4),
        )
        const acc = this.accounts.find((a) => a.id === session.account_id)
        if (acc && acc.balance_cu !== null) {
          acc.balance_cu = Number(
            Math.max(0, acc.balance_cu - session.rate.cu_per_hour / 3600).toFixed(2),
          )
        }
      }
      if (session.uptime_seconds !== null && session.uptime_seconds % 3 === 0) {
        if (session.metrics.gpu_percent !== null) {
          session.metrics.gpu_percent = Math.max(
            15,
            Math.min(98, session.metrics.gpu_percent + Math.round((Math.random() - 0.5) * 6)),
          )
        }
        session.metrics.sampled_at = nowIso
        this.emit('session.updated', session.id)
      }
    }

    // Progress active scheduler task
    const activeTask = this.tasks.find(
      (t) => t.status === 'queued' || t.status === 'requesting' || t.status === 'waiting',
    )
    if (activeTask && activeTask.next_attempt_at) {
      const due = Date.now() >= new Date(activeTask.next_attempt_at).getTime()
      if (due) {
        activeTask.attempts += 1
        const prio = activeTask.policy.priority
        const candidate = prio[(activeTask.attempts - 1) % prio.length]
        activeTask.current_gpu = candidate?.gpu ?? 'L4'

        if (activeTask.attempts >= 3) {
          const gpu = activeTask.current_gpu
          const hw = this.hardware.find((h) => h.gpu === gpu) ?? this.hardware[1]
          const newSessionId = `sess_${gpu.toLowerCase()}_${Date.now().toString().slice(-4)}`
          const claimBy = new Date(Date.now() + this.settings.claim_minutes * 60 * 1000).toISOString()
          const stopAt = new Date(Date.now() + this.settings.run_minutes * 60 * 1000).toISOString()
          const newSession: Session = {
            id: newSessionId,
            account_id: activeTask.account_id,
            task_id: activeTask.id,
            ownership: 'pilot',
            status: 'unclaimed',
            gpu,
            region: 'us-central1',
            metrics: {
              sampled_at: nowIso,
              gpu_name: `NVIDIA ${gpu}`,
              vram_total_mib: hw.vram_options_mib[0] ?? 23034,
              vram_used_mib: 1240,
              gpu_percent: 14,
              cpu_percent: 18,
              memory_percent: 22,
              disk_percent: 19,
            },
            rate: clone(hw.rate),
            estimated_cu: 0,
            started_at: nowIso,
            uptime_seconds: 1,
            claim_by: claimBy,
            stop_at: stopAt,
            ended_at: null,
            watchdog: 'armed',
            access: 'private_tunnel',
          }
          this.sessions.unshift(newSession)
          this.sessionLogs[newSessionId] = [
            {
              id: `log_${Date.now()}`,
              resource_id: newSessionId,
              at: nowIso,
              level: 'info',
              message: `Allocated ${gpu} (${newSession.metrics.vram_total_mib} MiB). Waiting for operator claim.`,
              gpu,
              code: null,
            },
          ]

          activeTask.status = 'succeeded'
          activeTask.session_id = newSessionId
          activeTask.next_attempt_at = null
          activeTask.finished_at = nowIso
          activeTask.error = null

          const log: Log = {
            id: `tlog_${Date.now()}`,
            resource_id: activeTask.id,
            at: nowIso,
            level: 'info',
            message: `Allocation succeeded: ${gpu} -> session ${newSessionId}`,
            gpu,
            code: null,
          }
          this.taskLogs[activeTask.id] = [...(this.taskLogs[activeTask.id] ?? []), log]
          this.taskAttempts[activeTask.id] = [
            {
              id: `att_${Date.now()}`,
              task_id: activeTask.id,
              number: activeTask.attempts,
              gpu,
              status: 'succeeded',
              started_at: nowIso,
              finished_at: nowIso,
              error: null,
              next_attempt_at: null,
              observed_count: 1,
              allocated_gpu: gpu,
              vram_mib: newSession.metrics.vram_total_mib,
            },
            ...(this.taskAttempts[activeTask.id] ?? []),
          ]
          this.emit('log.created', activeTask.id, log)
          this.emit('task.succeeded', activeTask.id)
          this.emit('session.updated', newSessionId)
        } else {
          activeTask.status = 'waiting'
          activeTask.next_attempt_at = new Date(Date.now() + 6000).toISOString()
          activeTask.error = {
            code: 'capacity_exhausted',
            message: `${activeTask.current_gpu} capacity exhausted; retrying after backoff`,
            request_id: `req_${Date.now().toString().slice(-5)}`,
          }
          const log: Log = {
            id: `tlog_${Date.now()}`,
            resource_id: activeTask.id,
            at: nowIso,
            level: 'warning',
            message: `Attempt #${activeTask.attempts} (${activeTask.current_gpu}): capacity_exhausted`,
            gpu: activeTask.current_gpu,
            code: 'capacity_exhausted',
          }
          this.taskLogs[activeTask.id] = [...(this.taskLogs[activeTask.id] ?? []), log]
          this.taskAttempts[activeTask.id] = [
            {
              id: `att_${Date.now()}`,
              task_id: activeTask.id,
              number: activeTask.attempts,
              gpu: activeTask.current_gpu,
              status: 'waiting',
              started_at: nowIso,
              finished_at: nowIso,
              error: 'capacity_exhausted',
              next_attempt_at: activeTask.next_attempt_at,
              observed_count: 0,
              allocated_gpu: null,
              vram_mib: null,
            },
            ...(this.taskAttempts[activeTask.id] ?? []),
          ]
          this.emit('log.created', activeTask.id, log)
          this.emit('task.updated', activeTask.id)
        }
      }
    }
  }

  // ---- Auth & Passkey Endpoints (v0.6.0) ----

  async getAuthSession(): Promise<AuthSessionStatus> {
    await delay(40)
    return {
      authenticated: true,
      method: 'cookie',
      passkey_registered: this.passkeys.length > 0,
      passkey_supported: true,
      rp_id: 'localhost',
    }
  }

  async loginWithToken(token: string): Promise<AuthSessionStatus> {
    await delay(80)
    if (!token.trim()) {
      throw new ApiError('令牌不能为空', 401, 'unauthorized')
    }
    return {
      authenticated: true,
      method: 'cookie',
      passkey_registered: this.passkeys.length > 0,
      passkey_supported: true,
      rp_id: 'localhost',
    }
  }

  async logoutSession(): Promise<Ack> {
    await delay(60)
    return { id: 'session', ok: true }
  }

  async getPasskeyLoginOptions(): Promise<WebAuthnOptionsJson> {
    await delay(60)
    return {
      challenge: 'bW9ja19jaGFsbGVuZ2VfZGF0YQ',
      rpId: 'localhost',
      allowCredentials: this.passkeys.map((p) => ({
        id: p.id,
        type: 'public-key',
      })),
    }
  }

  async verifyPasskeyLogin(
    _credential: Record<string, unknown>,
  ): Promise<AuthSessionStatus> {
    await delay(80)
    return {
      authenticated: true,
      method: 'cookie',
      passkey_registered: this.passkeys.length > 0,
      passkey_supported: true,
      rp_id: 'localhost',
    }
  }

  async getPasskeyRegisterOptions(): Promise<WebAuthnOptionsJson> {
    await delay(60)
    return {
      challenge: 'bW9ja19yZWdfY2hhbGxlbmdl',
      rp: { id: 'localhost', name: 'Colab Pilot' },
      user: {
        id: 'cGlsb3Qtb3BlcmF0b3I',
        name: 'operator',
        displayName: 'Colab Pilot Operator',
      },
      pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
    }
  }

  async verifyPasskeyRegister(
    _credential: Record<string, unknown>,
    label: string,
  ): Promise<PasskeySummary> {
    await delay(80)
    const item: PasskeySummary = {
      id: `pk_${Date.now().toString().slice(-6)}`,
      label: label.trim() || '1Password Passkey',
      created_at: new Date().toISOString(),
      last_used_at: null,
    }
    this.passkeys.unshift(item)
    return clone(item)
  }

  async getPasskeys(): Promise<Page<PasskeySummary>> {
    await delay(50)
    return clone({ items: this.passkeys, total: this.passkeys.length })
  }

  async deletePasskey(id: string): Promise<Ack> {
    await delay(60)
    this.passkeys = this.passkeys.filter((p) => p.id !== id)
    return { id, ok: true }
  }

  // ---- Contract Endpoints ----

  async getHealth(): Promise<Health> {
    await delay(50)
    return clone(this.health)
  }

  async getDashboard(): Promise<Dashboard> {
    await delay(80)
    const activeTask =
      this.tasks.find((t) =>
        ['queued', 'requesting', 'waiting', 'paused', 'reconciling'].includes(t.status),
      ) ??
      this.tasks[0] ??
      null
    const activeSession =
      this.sessions.find((s) => s.status === 'active' || s.status === 'unclaimed') ?? null

    return clone({
      health: this.health,
      account: this.accounts[0] ?? null,
      task: activeTask,
      session: activeSession,
      last_deployment: this.deployments[0] ?? null,
    })
  }

  async getAccounts(): Promise<Page<Account>> {
    await delay(60)
    return clone({ items: this.accounts, total: this.accounts.length })
  }

  async startGoogleOAuth(): Promise<OAuthStartResponse> {
    await delay(120)
    return {
      flow_id: `flow_${Date.now().toString().slice(-6)}`,
      authorization_url: 'https://accounts.google.com/o/oauth2/v2/auth?mock_flow=1',
      expires_at: new Date(Date.now() + 10 * 60 * 1000).toISOString(),
    }
  }

  async completeGoogleOAuth(payload: OAuthExchangeRequest): Promise<Account> {
    await delay(160)
    if (!payload.code.trim()) {
      throw new ApiError('授权码不能为空', 400, 'invalid_request', 'req_oauth_empty')
    }
    const acc = this.accounts[0]
    if (acc) {
      acc.status = 'connected'
      acc.sampled_at = new Date().toISOString()
      this.emit('account.low_balance', acc.id)
      return clone(acc)
    }
    const created: Account = {
      id: 'acc_primary',
      email: 'operator@example.invalid',
      status: 'connected',
      balance_cu: 342.65,
      rate: { source: 'unavailable', cu_per_hour: null, observed_at: null },
      assignment_count: 0,
      sampled_at: new Date().toISOString(),
    }
    this.accounts.push(created)
    return clone(created)
  }

  async logoutAccount(id: string): Promise<Ack> {
    await delay(140)
    const hasOwned = this.sessions.some(
      (s) => s.account_id === id && s.ownership === 'pilot' && s.status !== 'released',
    )
    if (hasOwned) {
      throw new ApiError(
        '仍有由 Colab Pilot 管理的运行中实例，请先停止实例后再退出登录。',
        409,
        'conflict',
        `req_logout_${Date.now().toString().slice(-4)}`,
      )
    }
    const acc = this.accounts.find((a) => a.id === id)
    if (acc) acc.status = 'expired'
    return { id, ok: true }
  }

  async getGpus(): Promise<Page<Hardware>> {
    await delay(60)
    return clone({ items: this.hardware, total: this.hardware.length })
  }

  async getPluginSchemas(kind?: Kind): Promise<Page<PluginSchema>> {
    await delay(60)
    if (kind === 'plugin') {
      return { items: [], total: 0 }
    }
    const items = kind
      ? INITIAL_PLUGIN_SCHEMAS.filter((s) => s.kind === kind)
      : INITIAL_PLUGIN_SCHEMAS
    return clone({ items, total: items.length })
  }

  async getTasks(): Promise<Page<Task>> {
    await delay(70)
    return clone({ items: this.tasks, total: this.tasks.length })
  }

  async getTaskLogs(id: string): Promise<Page<Log>> {
    await delay(60)
    const items = this.taskLogs[id] ?? []
    return clone({ items, total: items.length })
  }

  async createTask(payload: ScheduleRequest): Promise<Task> {
    await delay(120)
    const nowIso = new Date().toISOString()
    const policy = payload.policy ?? this.settings.policy
    const id = `task_${Date.now().toString().slice(-6)}`
    const task: Task = {
      id,
      account_id: payload.account_id,
      policy: clone(policy),
      template_id: payload.template_id ?? null,
      status: 'requesting',
      created_at: nowIso,
      deadline: new Date(Date.now() + policy.max_wait_seconds * 1000).toISOString(),
      next_attempt_at: new Date(Date.now() + 5000).toISOString(),
      attempts: 1,
      current_gpu: policy.priority[0]?.gpu ?? 'L4',
      session_id: null,
      error: null,
      finished_at: null,
    }
    this.tasks.unshift(task)
    const initLog: Log = {
      id: `tlog_init_${Date.now()}`,
      resource_id: id,
      at: nowIso,
      level: 'info',
      message: `Scheduler task created: priority=${policy.priority.map((c) => c.gpu).join('>')}`,
      gpu: task.current_gpu,
      code: null,
    }
    this.taskLogs[id] = [initLog]
    this.taskAttempts[id] = [
      {
        id: `att_init_${Date.now()}`,
        task_id: id,
        number: 1,
        gpu: task.current_gpu ?? 'L4',
        status: 'requesting',
        started_at: nowIso,
        finished_at: null,
        error: null,
        next_attempt_at: task.next_attempt_at,
        observed_count: null,
        allocated_gpu: null,
        vram_mib: null,
      },
    ]
    this.ensureTicker()
    this.emit('task.started', id, initLog)
    return clone(task)
  }

  async preflightScheduler(payload: ScheduleRequest): Promise<Preflight> {
    await delay(80)
    const nowIso = new Date().toISOString()
    const policy = payload.policy ?? this.settings.policy
    const acc = this.accounts.find((a) => a.id === payload.account_id) ?? this.accounts[0]
    const balance = acc?.balance_cu ?? null
    const reserve = this.settings.reserve_cu
    const budget =
      balance !== null
        ? Math.max(
            0,
            Math.min(this.settings.max_session_cu, Number((balance - reserve).toFixed(2))),
          )
        : null

    const blockers: Preflight['blockers'] = []
    if (this.health.provider === 'colab') {
      blockers.push('unsupported')
    }
    if (budget !== null && budget <= 0) {
      blockers.push('low_balance')
    }

    const candidates: CandidateCheck[] = policy.priority.map((c) => {
      const hw = this.hardware.find((h) => h.gpu === c.gpu)
      const rate = hw?.rate ?? {
        source: 'unavailable' as const,
        cu_per_hour: null,
        observed_at: null,
      }
      const candBlockers: CandidateCheck['blockers'] = []
      if (
        policy.max_cu_per_hour !== null &&
        rate.cu_per_hour !== null &&
        rate.cu_per_hour > policy.max_cu_per_hour
      ) {
        candBlockers.push('rate_exceeded')
      }
      const affordableSeconds =
        budget !== null && rate.cu_per_hour !== null && rate.cu_per_hour > 0
          ? Math.floor((budget / rate.cu_per_hour) * 3600)
          : null
      const horizonSec =
        affordableSeconds !== null
          ? Math.min(affordableSeconds, this.settings.run_minutes * 60)
          : null
      const projectedCu =
        horizonSec !== null && rate.cu_per_hour !== null
          ? Number(((horizonSec / 3600) * rate.cu_per_hour).toFixed(2))
          : null

      return {
        gpu: c.gpu,
        min_vram_mib: Math.max(policy.min_vram_mib, c.min_vram_mib),
        rate: clone(rate),
        affordable_seconds: affordableSeconds,
        projected_cu: projectedCu,
        blockers: candBlockers,
      }
    })

    const hasUsableCandidate = candidates.some((c) => c.blockers.length === 0)
    const allowed = blockers.length === 0 && hasUsableCandidate

    return clone({
      provider: this.health.provider === 'colab' ? 'colab' : 'mock',
      account_id: payload.account_id,
      checked_at: nowIso,
      allowed,
      balance_cu: balance,
      reserve_cu: reserve,
      budget_cu: budget,
      run_minutes: this.settings.run_minutes,
      claim_minutes: this.settings.claim_minutes,
      retry_at: null,
      blockers,
      candidates,
    })
  }

  async getTaskAttempts(
    id: string,
    limit = 20,
    offset = 0,
  ): Promise<Page<AttemptRecord>> {
    await delay(60)
    const all = this.taskAttempts[id] ?? []
    return clone({ items: all.slice(offset, offset + limit), total: all.length })
  }

  async pauseTask(id: string): Promise<Task> {
    await delay(90)
    const task = this.tasks.find((t) => t.id === id)
    if (!task) throw new ApiError('任务不存在', 404, 'not_found', 'req_pause_404')
    task.status = 'paused'
    task.next_attempt_at = null
    this.emit('task.updated', id)
    return clone(task)
  }

  async resumeTask(id: string): Promise<Task> {
    await delay(90)
    const task = this.tasks.find((t) => t.id === id)
    if (!task) throw new ApiError('任务不存在', 404, 'not_found', 'req_resume_404')
    task.status = 'waiting'
    task.next_attempt_at = new Date(Date.now() + 4000).toISOString()
    this.emit('task.updated', id)
    return clone(task)
  }

  async cancelTask(id: string): Promise<Task> {
    await delay(90)
    const task = this.tasks.find((t) => t.id === id)
    if (!task) throw new ApiError('任务不存在', 404, 'not_found', 'req_cancel_404')
    task.status = 'cancelled'
    task.next_attempt_at = null
    task.finished_at = new Date().toISOString()
    this.emit('task.updated', id)
    return clone(task)
  }

  async getSessions(): Promise<Page<Session>> {
    await delay(70)
    return clone({ items: this.sessions, total: this.sessions.length })
  }

  async getSessionMetrics(id: string): Promise<Metrics> {
    await delay(60)
    const session = this.sessions.find((s) => s.id === id)
    if (!session) throw new ApiError('实例不存在', 404, 'not_found')
    return clone(session.metrics)
  }

  async getSessionLogs(id: string): Promise<Page<Log>> {
    await delay(60)
    const items = this.sessionLogs[id] ?? []
    return clone({ items, total: items.length })
  }

  async claimSession(id: string): Promise<Session> {
    await delay(100)
    const session = this.sessions.find((s) => s.id === id)
    if (!session) throw new ApiError('实例不存在', 404, 'not_found')
    if (session.ownership !== 'pilot') {
      throw new ApiError('外部或未知归属实例不可操作', 403, 'forbidden')
    }
    session.status = 'active'
    session.claim_by = null
    this.sessionLogs[id] = [
      ...(this.sessionLogs[id] ?? []),
      {
        id: `slog_${Date.now()}`,
        resource_id: id,
        at: new Date().toISOString(),
        level: 'info',
        message: 'Operator claimed session; claim_by cleared.',
        gpu: session.gpu,
        code: null,
      },
    ]
    this.emit('session.updated', id)
    return clone(session)
  }

  async extendSession(id: string, body: ExtendRequest): Promise<Session> {
    await delay(100)
    const session = this.sessions.find((s) => s.id === id)
    if (!session) throw new ApiError('实例不存在', 404, 'not_found')
    if (session.ownership !== 'pilot') {
      throw new ApiError('外部或未知归属实例不可延长', 403, 'forbidden')
    }
    const baseMs = session.stop_at ? new Date(session.stop_at).getTime() : Date.now()
    session.stop_at = new Date(baseMs + body.minutes * 60 * 1000).toISOString()
    this.sessionLogs[id] = [
      ...(this.sessionLogs[id] ?? []),
      {
        id: `slog_${Date.now()}`,
        resource_id: id,
        at: new Date().toISOString(),
        level: 'info',
        message: `Extended session stop_at by +${body.minutes} minutes`,
        gpu: session.gpu,
        code: null,
      },
    ]
    this.emit('session.updated', id)
    return clone(session)
  }

  async stopSession(id: string): Promise<Session> {
    await delay(130)
    const session = this.sessions.find((s) => s.id === id)
    if (!session) throw new ApiError('实例不存在', 404, 'not_found')
    if (session.ownership !== 'pilot') {
      throw new ApiError('外部或未知归属实例不可停止', 403, 'forbidden')
    }
    session.status = 'releasing'
    this.emit('session.stopping', id)
    setTimeout(() => {
      const target = this.sessions.find((s) => s.id === id)
      if (target) {
        target.status = 'released'
        target.ended_at = new Date().toISOString()
        this.history.unshift({
          task: null,
          session: clone(target),
          wait_seconds: null,
          measured_cu: target.estimated_cu,
        })
        this.sessions = this.sessions.filter((s) => s.id !== id)
        this.emit('session.released', id)
      }
    }, 1500)
    return clone(session)
  }

  async getTemplates(): Promise<Page<Template>> {
    await delay(70)
    return clone({ items: this.templates, total: this.templates.length })
  }

  async createTemplate(input: TemplateInput): Promise<Template> {
    await delay(100)
    const created: Template = {
      ...clone(input),
      id: `tpl_${Date.now().toString().slice(-6)}`,
      is_default: false,
      updated_at: new Date().toISOString(),
    }
    this.templates.unshift(created)
    this.emit('template.updated', created.id)
    return clone(created)
  }

  async updateTemplate(id: string, input: TemplateInput): Promise<Template> {
    await delay(100)
    const idx = this.templates.findIndex((t) => t.id === id)
    if (idx === -1) throw new ApiError('模板不存在', 404, 'not_found')
    const updated: Template = {
      ...clone(input),
      id,
      is_default: this.templates[idx].is_default,
      updated_at: new Date().toISOString(),
    }
    this.templates[idx] = updated
    this.emit('template.updated', id)
    return clone(updated)
  }

  async deleteTemplate(id: string): Promise<Ack> {
    await delay(90)
    this.templates = this.templates.filter((t) => t.id !== id)
    this.emit('template.updated', id)
    return { id, ok: true }
  }

  async copyTemplate(id: string): Promise<Template> {
    await delay(90)
    const src = this.templates.find((t) => t.id === id)
    if (!src) throw new ApiError('模板不存在', 404, 'not_found')
    const copy: Template = {
      ...clone(src),
      id: `tpl_${Date.now().toString().slice(-6)}`,
      name: `${src.name} (副本)`,
      is_default: false,
      updated_at: new Date().toISOString(),
    }
    this.templates.unshift(copy)
    this.emit('template.updated', copy.id)
    return clone(copy)
  }

  async setDefaultTemplate(id: string): Promise<Template> {
    await delay(90)
    let found: Template | null = null
    this.templates = this.templates.map((t) => {
      const next = { ...t, is_default: t.id === id }
      if (t.id === id) found = next
      return next
    })
    if (!found) throw new ApiError('模板不存在', 404, 'not_found')
    this.emit('template.updated', id)
    return clone(found)
  }

  async exportTemplate(id: string): Promise<TemplateInput> {
    await delay(60)
    const src = this.templates.find((t) => t.id === id)
    if (!src) throw new ApiError('模板不存在', 404, 'not_found')
    return clone({
      name: src.name,
      kind: src.kind,
      parameters: src.parameters,
      plugin: src.plugin,
    })
  }

  async importTemplate(input: TemplateInput): Promise<Template> {
    return this.createTemplate(input)
  }

  async getTemplatePlan(id: string): Promise<DeploymentPlan> {
    await delay(60)
    const tpl = this.templates.find((t) => t.id === id)
    if (!tpl) throw new ApiError('模板不存在', 404, 'not_found')

    if (tpl.kind === 'clean') {
      return {
        kind: 'clean',
        simulation_only: true,
        deployable: true,
        required_files: [],
        services: [],
        skipped_stages: ['install_dependencies', 'download_model', 'start_service', 'health_check'],
        blockers: [],
      }
    }
    if (tpl.kind === 'comfyui') {
      return {
        kind: 'comfyui',
        simulation_only: true,
        deployable: true,
        required_files: ['/content/ComfyUI/models/checkpoints'],
        services: ['127.0.0.1:8188'],
        skipped_stages: ['download_model'],
        blockers: [],
      }
    }
    if (tpl.kind === 'llama_cpp') {
      const modelFile = String(tpl.parameters.model_file ?? 'demo.gguf')
      return {
        kind: 'llama_cpp',
        simulation_only: true,
        deployable: true,
        required_files: [`/content/models/${modelFile}`],
        services: ['127.0.0.1:8080'],
        skipped_stages: ['download_model'],
        blockers: [],
      }
    }
    if (tpl.kind === 'jupyter') {
      return {
        kind: 'jupyter',
        simulation_only: true,
        deployable: true,
        required_files: [],
        services: ['127.0.0.1:8888'],
        skipped_stages: ['download_model'],
        blockers: [],
      }
    }
    return {
      kind: tpl.kind,
      simulation_only: true,
      deployable: false,
      required_files: [],
      services: [],
      skipped_stages: [],
      blockers: ['plugin_untrusted'],
    }
  }

  async getDeployments(): Promise<Page<Deployment>> {
    await delay(70)
    return clone({ items: this.deployments, total: this.deployments.length })
  }

  async getLastDeployment(): Promise<Deployment | null> {
    await delay(60)
    return this.deployments[0] ? clone(this.deployments[0]) : null
  }

  async getDeploymentLogs(id: string): Promise<Page<Log>> {
    await delay(60)
    const items = this.deploymentLogs[id] ?? []
    return clone({ items, total: items.length })
  }

  async createDeployment(payload: DeployRequest): Promise<Deployment> {
    await delay(120)
    const tpl = this.templates.find((t) => t.id === payload.template_id)
    if (!tpl) throw new ApiError('模板不存在', 404, 'not_found')
    if (tpl.kind === 'minimax_h3' || tpl.kind === 'plugin') {
      throw new ApiError(
        `应用类型 ${tpl.kind} 当前仅支持保存草稿，尚不可部署`,
        501,
        'unsupported',
        `req_dep_${Date.now().toString().slice(-4)}`,
      )
    }
    const id = `dep_${Date.now().toString().slice(-6)}`
    const nowIso = new Date().toISOString()

    if (tpl.kind === 'clean') {
      const dep: Deployment = {
        id,
        session_id: payload.session_id,
        template_id: tpl.id,
        configuration: {
          name: tpl.name,
          kind: tpl.kind,
          parameters: clone(tpl.parameters),
          plugin: clone(tpl.plugin),
        },
        status: 'succeeded',
        stages: [
          { name: 'acquire_runtime', status: 'succeeded', started_at: nowIso, finished_at: nowIso, error: null },
          { name: 'check_hardware', status: 'succeeded', started_at: nowIso, finished_at: nowIso, error: null },
          { name: 'install_dependencies', status: 'skipped', started_at: null, finished_at: null, error: null },
          { name: 'download_model', status: 'skipped', started_at: null, finished_at: null, error: null },
          { name: 'start_service', status: 'skipped', started_at: null, finished_at: null, error: null },
          { name: 'health_check', status: 'skipped', started_at: null, finished_at: null, error: null },
          { name: 'complete', status: 'succeeded', started_at: nowIso, finished_at: nowIso, error: null },
        ],
        created_at: nowIso,
        finished_at: nowIso,
        error: null,
      }
      this.deployments.unshift(dep)
      this.deploymentLogs[id] = [
        {
          id: `dlog_${Date.now()}`,
          resource_id: id,
          at: nowIso,
          level: 'info',
          message: `Clean runtime verified on session ${payload.session_id} (simulation snapshot)`,
          gpu: null,
          code: null,
        },
      ]
      this.emit('deployment.succeeded', id)
      return clone(dep)
    }

    // Simulated async application deployment for comfyui / llama_cpp / jupyter
    const dep: Deployment = {
      id,
      session_id: payload.session_id,
      template_id: tpl.id,
      configuration: {
        name: tpl.name,
        kind: tpl.kind,
        parameters: clone(tpl.parameters),
        plugin: clone(tpl.plugin),
      },
      status: 'running',
      stages: [
        { name: 'acquire_runtime', status: 'succeeded', started_at: nowIso, finished_at: nowIso, error: null },
        { name: 'check_hardware', status: 'succeeded', started_at: nowIso, finished_at: nowIso, error: null },
        { name: 'install_dependencies', status: 'running', started_at: nowIso, finished_at: null, error: null },
        { name: 'download_model', status: 'skipped', started_at: null, finished_at: null, error: null },
        { name: 'start_service', status: 'pending', started_at: null, finished_at: null, error: null },
        { name: 'health_check', status: 'pending', started_at: null, finished_at: null, error: null },
        { name: 'complete', status: 'pending', started_at: null, finished_at: null, error: null },
      ],
      created_at: nowIso,
      finished_at: null,
      error: null,
    }
    this.deployments.unshift(dep)
    this.deploymentLogs[id] = [
      {
        id: `dlog_${Date.now()}`,
        resource_id: id,
        at: nowIso,
        level: 'info',
        message: `Started simulated deployment (${tpl.kind}) on session ${payload.session_id}`,
        gpu: null,
        code: null,
      },
    ]
    this.emit('deployment.started', id)
    return clone(dep)
  }

  async cancelDeployment(id: string): Promise<Deployment> {
    await delay(100)
    const dep = this.deployments.find((d) => d.id === id)
    if (!dep) throw new ApiError('部署记录不存在', 404, 'not_found')
    if (dep.status !== 'pending' && dep.status !== 'running') {
      throw new ApiError('已结束的部署无法取消', 409, 'conflict')
    }
    const nowIso = new Date().toISOString()
    dep.status = 'cancelled'
    dep.finished_at = nowIso
    if (dep.stages) {
      dep.stages = dep.stages.map((s) =>
        s.status === 'pending' || s.status === 'running'
          ? { ...s, status: 'cancelled', finished_at: nowIso }
          : s,
      )
    }
    const log: Log = {
      id: `dlog_cancel_${Date.now()}`,
      resource_id: id,
      at: nowIso,
      level: 'warning',
      message: 'Deployment cancelled by operator; underlying session remains active.',
      gpu: null,
      code: null,
    }
    this.deploymentLogs[id] = [...(this.deploymentLogs[id] ?? []), log]
    this.emit('log.created', id, log)
    this.emit('deployment.cancelled', id)
    return clone(dep)
  }

  async redeploy(id: string): Promise<Deployment> {
    const prev = this.deployments.find((d) => d.id === id)
    if (!prev || !prev.template_id) {
      throw new ApiError('找不到可重部署的记录', 404, 'not_found')
    }
    return this.createDeployment({
      session_id: prev.session_id,
      template_id: prev.template_id,
    })
  }

  async getHistory(params: {
    limit?: number
    offset?: number
    gpu?: Gpu
    status?: string
    from?: string
    to?: string
  }): Promise<Page<HistoryItem>> {
    await delay(80)
    let list = [...this.history]
    if (params.gpu) {
      list = list.filter(
        (h) => h.session?.gpu === params.gpu || h.task?.current_gpu === params.gpu,
      )
    }
    if (params.status) {
      list = list.filter(
        (h) => h.task?.status === params.status || h.session?.status === params.status,
      )
    }
    if (params.from) {
      const fromTs = new Date(params.from).getTime()
      list = list.filter((h) => {
        const ts = h.task?.created_at ?? h.session?.started_at
        return ts ? new Date(ts).getTime() >= fromTs : true
      })
    }
    if (params.to) {
      const toTs = new Date(params.to).getTime()
      list = list.filter((h) => {
        const ts = h.task?.created_at ?? h.session?.started_at
        return ts ? new Date(ts).getTime() < toTs : true
      })
    }
    const total = list.length
    const offset = params.offset ?? 0
    const limit = params.limit ?? 20
    return clone({ items: list.slice(offset, offset + limit), total })
  }

  async getAnalytics(groupBy: AnalyticsGroupBy, _gpu?: Gpu): Promise<Page<Bucket>> {
    await delay(80)
    const map: Record<AnalyticsGroupBy, Bucket[]> = {
      gpu: ANALYTICS_BY_GPU,
      day: ANALYTICS_BY_DAY,
      month: ANALYTICS_BY_MONTH,
      hour: ANALYTICS_BY_HOUR,
      weekday_hour: ANALYTICS_BY_WEEKDAY_HOUR,
    }
    const items = map[groupBy] ?? []
    return clone({ items, total: items.length })
  }

  async getTelegram(): Promise<Telegram> {
    await delay(60)
    return clone(this.telegram)
  }

  async updateTelegram(body: ToggleRequest): Promise<Telegram> {
    await delay(100)
    this.telegram = {
      ...this.telegram,
      enabled: body.enabled,
      connected: body.enabled && this.telegram.configured,
      events: {
        ...(this.telegram.events ?? {}),
        ...(body.events ?? {}),
      },
    }
    return clone(this.telegram)
  }

  async testTelegram(): Promise<Ack> {
    await delay(120)
    if (!this.telegram.enabled || !this.telegram.configured) {
      throw new ApiError('Telegram 未启用或未配置', 409, 'conflict', 'req_tg_test_409')
    }
    return { id: `tg_test_${Date.now().toString().slice(-5)}`, ok: true }
  }

  async getSettings(): Promise<Settings> {
    await delay(60)
    return clone(this.settings)
  }

  async updateSettings(next: Settings): Promise<Settings> {
    await delay(100)
    this.settings = clone(next)
    this.emit('settings.updated', null)
    return clone(this.settings)
  }
}

export const mockEngine = new MockEngine()
