/**
 * Types generated strictly from contracts/openapi.json (v0.6.0) & contracts/enums.json.
 * Do not invent fields that diverge from the backend contract.
 */

export type ErrorCode =
  | 'unauthorized'
  | 'forbidden'
  | 'invalid_request'
  | 'not_found'
  | 'conflict'
  | 'idempotency_conflict'
  | 'capacity_exhausted'
  | 'quota_exceeded'
  | 'permission_denied'
  | 'network_error'
  | 'auth_expired'
  | 'rate_limited'
  | 'low_balance'
  | 'rate_unknown'
  | 'rate_exceeded'
  | 'hardware_mismatch'
  | 'ownership_unknown'
  | 'allocation_uncertain'
  | 'plugin_untrusted'
  | 'deployment_failed'
  | 'unsupported'
  | 'timeout'
  | 'provider_unavailable'
  | 'internal_error'

export type EventType =
  | 'task.started'
  | 'task.updated'
  | 'task.succeeded'
  | 'task.timed_out'
  | 'task.failed'
  | 'deployment.started'
  | 'deployment.updated'
  | 'deployment.cancelled'
  | 'deployment.succeeded'
  | 'deployment.failed'
  | 'account.low_balance'
  | 'account.auth_expired'
  | 'session.updated'
  | 'session.stopping'
  | 'session.disconnected'
  | 'session.released'
  | 'log.created'
  | 'settings.updated'
  | 'template.updated'
  | 'resync_required'

export type NotificationEvent =
  | 'task.started'
  | 'task.succeeded'
  | 'task.timed_out'
  | 'task.failed'
  | 'deployment.started'
  | 'deployment.updated'
  | 'deployment.cancelled'
  | 'deployment.succeeded'
  | 'deployment.failed'
  | 'account.low_balance'
  | 'account.auth_expired'
  | 'session.stopping'
  | 'session.disconnected'
  | 'session.released'

export type Gpu = 'T4' | 'L4' | 'G4' | 'A100' | 'H100'

export type DeploymentState = 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled'

export type StageName =
  | 'acquire_runtime'
  | 'check_hardware'
  | 'install_dependencies'
  | 'download_model'
  | 'start_service'
  | 'health_check'
  | 'complete'

export type StageStatus =
  | 'pending'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'skipped'
  | 'cancelled'

export type Kind = 'clean' | 'comfyui' | 'minimax_h3' | 'llama_cpp' | 'jupyter' | 'plugin'

export type SessionState =
  | 'verifying'
  | 'unclaimed'
  | 'active'
  | 'releasing'
  | 'released'
  | 'disconnected'
  | 'unknown'

export type TaskState =
  | 'queued'
  | 'requesting'
  | 'waiting'
  | 'paused'
  | 'reconciling'
  | 'succeeded'
  | 'failed'
  | 'timed_out'
  | 'cancelled'

export type LogLevel = 'info' | 'warning' | 'error'
export type HealthStatus = 'ok' | 'degraded'
export type HealthProvider = 'disabled' | 'mock' | 'colab'
export type AccountStatus = 'connected' | 'expired' | 'unavailable'
export type RateSource = 'estimated' | 'measured' | 'provider_reported' | 'unavailable'
export type MetricsSource = 'unavailable' | 'mock' | 'operator_ssh'
export type SessionOwnership = 'pilot' | 'external' | 'unknown'
export type SessionWatchdog = 'unavailable' | 'armed' | 'failed'
export type SessionAccess = 'unavailable' | 'private_tunnel'
export type AnalyticsGroupBy = 'gpu' | 'hour' | 'day' | 'month' | 'weekday_hour'
export type ConnectionState = 'connected' | 'reconnecting' | 'disconnected' | 'auth_failed'

export interface ApiErrorBody {
  code: ErrorCode
  message: string
  request_id: string
  retry_after_seconds?: number | null
}

export interface Log {
  id: string
  resource_id: string
  at: string
  level: LogLevel
  message: string
  gpu: Gpu | null
  code: ErrorCode | null
}

export interface WsEventFrame {
  sequence: number
  type: EventType
  at: string
  resource_id: string | null
  request_id: string | null
  log: Log | null
}

export interface WsReadyFrame {
  type: 'ready'
  latest: number
}

export interface Health {
  status: HealthStatus
  version: string
  provider: HealthProvider
}

export interface Rate {
  source: RateSource
  cu_per_hour: number | null
  observed_at: string | null
}

export interface Account {
  id: string
  email: string | null
  status: AccountStatus
  balance_cu: number | null
  rate: Rate
  assignment_count: number | null
  sampled_at: string | null
}

export interface Candidate {
  gpu: Gpu
  min_vram_mib: number
}

export interface RetryPolicy {
  initial_seconds: number
  cap_seconds: number
  multiplier: number
  jitter_fraction: number
}

export interface Policy {
  priority: Candidate[]
  min_vram_mib: number
  max_cu_per_hour: number | null
  max_wait_seconds: number
  retry: RetryPolicy
}

export interface Hardware {
  gpu: Gpu
  selectable: boolean
  vram_options_mib: number[]
  rate: Rate
}

export interface Metrics {
  source?: MetricsSource
  sampled_at: string | null
  gpu_name: string | null
  vram_total_mib: number | null
  vram_used_mib: number | null
  gpu_percent: number | null
  cpu_percent: number | null
  memory_percent: number | null
  disk_percent: number | null
}

export interface Session {
  id: string
  account_id: string
  task_id: string | null
  ownership: SessionOwnership
  status: SessionState
  gpu: Gpu | null
  region: string | null
  metrics: Metrics
  rate: Rate
  estimated_cu: number | null
  started_at: string | null
  uptime_seconds: number | null
  claim_by: string | null
  stop_at: string | null
  ended_at: string | null
  watchdog: SessionWatchdog
  access: SessionAccess
}

export interface Task {
  id: string
  account_id: string
  policy: Policy
  template_id: string | null
  status: TaskState
  created_at: string
  deadline: string
  next_attempt_at: string | null
  attempts: number
  current_gpu: Gpu | null
  session_id: string | null
  error: ApiErrorBody | null
  finished_at: string | null
}

export interface PluginSpec {
  source: string
  revision: string
  permissions: string[]
  needs: string[]
  trusted: boolean
}

export type ScalarParamValue = string | number | boolean

export interface JsonSchemaProperty {
  type?: 'string' | 'integer' | 'number' | 'boolean'
  title?: string
  description?: string
  default?: ScalarParamValue
  enum?: ScalarParamValue[]
  pattern?: string
  minLength?: number
  maxLength?: number
  minimum?: number
  maximum?: number
}

export interface JsonSchemaObject {
  type?: 'object'
  title?: string
  additionalProperties?: boolean
  required?: string[]
  properties?: Record<string, JsonSchemaProperty>
}

export interface PluginSchema {
  kind: Kind
  source: 'pilot'
  can_save: boolean
  deployable: boolean
  needs: string[]
  parameters_schema: JsonSchemaObject
}

export interface TemplateInput {
  name: string
  kind: Kind
  parameters: Record<string, ScalarParamValue>
  plugin: PluginSpec | null
}

export interface Template extends TemplateInput {
  id: string
  is_default: boolean
  updated_at: string
}

export interface Stage {
  name: StageName
  status: StageStatus
  started_at?: string | null
  finished_at?: string | null
  error?: ErrorCode | null
}

export interface DeploymentPlan {
  kind: Kind
  simulation_only?: boolean
  deployable: boolean
  required_files: string[]
  services: string[]
  skipped_stages: StageName[]
  blockers: ErrorCode[]
}

export interface Deployment {
  id: string
  session_id: string
  template_id: string | null
  configuration: TemplateInput
  status: DeploymentState
  stages?: Stage[]
  created_at: string
  finished_at: string | null
  error: ErrorCode | ApiErrorBody | null
}

export interface Dashboard {
  health: Health
  account: Account | null
  task: Task | null
  session: Session | null
  last_deployment: Deployment | null
}

export interface Settings {
  policy: Policy
  max_concurrent_requests: number
  max_sessions: number
  run_minutes: number
  max_session_cu: number
  reserve_cu: number
  claim_minutes: number
  release_on_deploy_failure: boolean
}

export type TelegramEventMap = Record<NotificationEvent, boolean>

export interface Telegram {
  configured: boolean
  enabled: boolean
  connected: boolean
  events?: Partial<TelegramEventMap>
}

export interface HistoryItem {
  task: Task | null
  session: Session | null
  wait_seconds: number | null
  measured_cu: number | null
}

export interface Bucket {
  key: string
  requests: number
  successes: number
  success_ratio: number | null
  average_wait_seconds: number | null
  runtime_seconds: number | null
  estimated_cu: number | null
  measured_cu: number | null
}

export interface Page<T> {
  items: T[]
  total: number
}

export interface OAuthStartResponse {
  flow_id: string
  authorization_url: string
  expires_at: string
}

export interface OAuthExchangeRequest {
  flow_id: string
  code: string
}

export interface Ack {
  id: string
  ok: boolean
}

export interface CandidateCheck {
  gpu: Gpu
  min_vram_mib: number
  rate: Rate
  affordable_seconds: number | null
  projected_cu: number | null
  blockers: ErrorCode[]
}

export interface Preflight {
  provider: 'mock' | 'colab'
  account_id: string
  checked_at: string
  allowed: boolean
  balance_cu: number | null
  reserve_cu: number
  budget_cu: number | null
  run_minutes: number
  claim_minutes: number
  retry_at?: string | null
  blockers: ErrorCode[]
  candidates: CandidateCheck[]
}

export interface AttemptRecord {
  id: string
  task_id: string
  number: number
  gpu: Gpu
  status: TaskState
  started_at: string
  finished_at?: string | null
  error?: ErrorCode | null
  next_attempt_at?: string | null
  observed_count?: number | null
  allocated_gpu?: Gpu | null
  vram_mib?: number | null
}

export interface ScheduleRequest {
  account_id: string
  policy?: Policy | null
  template_id?: string | null
}

export interface DeployRequest {
  session_id: string
  template_id: string
}

export interface ExtendRequest {
  minutes: number
}

export interface ToggleRequest {
  enabled: boolean
  events?: Partial<TelegramEventMap>
}

export type AuthMethod = 'bearer' | 'cookie' | 'none'

export interface AuthSessionStatus {
  authenticated: boolean
  method: AuthMethod
  passkey_registered: boolean
  passkey_supported: boolean
  rp_id: string | null
}

export interface PasskeySummary {
  id: string
  label: string
  created_at: string
  last_used_at: string | null
}

export type WebAuthnOptionsJson = Record<string, unknown>

export interface AppNotification {
  id: string
  title: string
  body: string
  severity: 'info' | 'warn' | 'error'
  createdAt: string
  read: boolean
}
