import type {
  Account,
  Bucket,
  Deployment,
  Hardware,
  Health,
  HistoryItem,
  Log,
  PluginSchema,
  Session,
  Settings,
  Task,
  Telegram,
  Template,
} from '@/types/api'

const now = Date.now()
const minsAgo = (m: number) => new Date(now - m * 60 * 1000).toISOString()
const minsFromNow = (m: number) => new Date(now + m * 60 * 1000).toISOString()
const hoursAgo = (h: number) => new Date(now - h * 3600 * 1000).toISOString()

export const INITIAL_HEALTH: Health = {
  status: 'ok',
  version: '0.5.0',
  provider: 'mock',
}

export const INITIAL_ACCOUNTS: Account[] = [
  {
    id: 'acc_primary',
    email: 'operator@example.invalid',
    status: 'connected',
    balance_cu: 342.65,
    rate: {
      source: 'measured',
      cu_per_hour: 1.96,
      observed_at: minsAgo(2),
    },
    assignment_count: 1,
    sampled_at: minsAgo(1),
  },
]

export const INITIAL_HARDWARE: Hardware[] = [
  {
    gpu: 'T4',
    selectable: true,
    vram_options_mib: [15360],
    rate: { source: 'measured', cu_per_hour: 1.14, observed_at: hoursAgo(4) },
  },
  {
    gpu: 'L4',
    selectable: true,
    vram_options_mib: [23034],
    rate: { source: 'measured', cu_per_hour: 1.96, observed_at: minsAgo(2) },
  },
  {
    gpu: 'G4',
    selectable: true,
    vram_options_mib: [24576],
    rate: { source: 'estimated', cu_per_hour: 2.35, observed_at: hoursAgo(12) },
  },
  {
    gpu: 'A100',
    selectable: true,
    vram_options_mib: [40960, 81920],
    rate: { source: 'measured', cu_per_hour: 6.72, observed_at: hoursAgo(6) },
  },
  {
    gpu: 'H100',
    selectable: true,
    vram_options_mib: [81920],
    rate: { source: 'provider_reported', cu_per_hour: 13.15, observed_at: hoursAgo(18) },
  },
]

export const INITIAL_SETTINGS: Settings = {
  policy: {
    priority: [
      { gpu: 'L4', min_vram_mib: 0 },
      { gpu: 'H100', min_vram_mib: 0 },
      { gpu: 'A100', min_vram_mib: 80000 },
    ],
    min_vram_mib: 0,
    max_cu_per_hour: null,
    max_wait_seconds: 7200,
    retry: {
      initial_seconds: 60,
      cap_seconds: 180,
      multiplier: 2.0,
      jitter_fraction: 0.2,
    },
  },
  max_concurrent_requests: 1,
  max_sessions: 1,
  run_minutes: 120,
  max_session_cu: 30,
  reserve_cu: 50,
  claim_minutes: 15,
  release_on_deploy_failure: true,
}

export const INITIAL_TELEGRAM: Telegram = {
  configured: true,
  enabled: true,
  connected: true,
  events: {
    'task.started': true,
    'task.succeeded': true,
    'task.timed_out': true,
    'task.failed': true,
    'deployment.started': true,
    'deployment.succeeded': true,
    'deployment.failed': true,
    'account.low_balance': true,
    'account.auth_expired': true,
    'session.stopping': true,
    'session.disconnected': true,
    'session.released': true,
  },
}

export const INITIAL_PLUGIN_SCHEMAS: PluginSchema[] = [
  {
    kind: 'clean',
    source: 'pilot',
    can_save: true,
    deployable: true,
    needs: [],
    parameters_schema: {
      additionalProperties: false,
      properties: {},
      title: 'Clean',
      type: 'object',
    },
  },
  {
    kind: 'comfyui',
    source: 'pilot',
    can_save: true,
    deployable: true,
    needs: [],
    parameters_schema: {
      additionalProperties: false,
      properties: {
        precision: {
          default: 'auto',
          enum: ['auto', 'fp16', 'bf16'],
          title: 'Precision',
          type: 'string',
        },
        low_vram: {
          default: false,
          title: 'Low Vram',
          type: 'boolean',
        },
      },
      title: 'ComfyUI',
      type: 'object',
    },
  },
  {
    kind: 'minimax_h3',
    source: 'pilot',
    can_save: true,
    deployable: false,
    needs: ['hf_token'],
    parameters_schema: {
      additionalProperties: false,
      properties: {
        preset: {
          default: 'minimax-h3-studio',
          enum: [
            'minimax-h3-studio',
            'minimax-h3-storyboard',
            'minimax-h3-hero-full',
            'minimax-h3-turbo',
          ],
          title: 'Preset',
          type: 'string',
        },
      },
      title: 'MiniMax',
      type: 'object',
    },
  },
  {
    kind: 'llama_cpp',
    source: 'pilot',
    can_save: true,
    deployable: true,
    needs: [],
    parameters_schema: {
      additionalProperties: false,
      properties: {
        model_file: {
          maxLength: 160,
          minLength: 6,
          pattern: '^[A-Za-z0-9_][A-Za-z0-9._-]*\\.gguf$',
          title: 'Model File',
          type: 'string',
        },
        context_size: {
          default: 4096,
          maximum: 131072,
          minimum: 512,
          title: 'Context Size',
          type: 'integer',
        },
        gpu_layers: {
          default: 99,
          maximum: 999,
          minimum: 0,
          title: 'Gpu Layers',
          type: 'integer',
        },
      },
      required: ['model_file'],
      title: 'Llama',
      type: 'object',
    },
  },
  {
    kind: 'jupyter',
    source: 'pilot',
    can_save: true,
    deployable: true,
    needs: [],
    parameters_schema: {
      additionalProperties: false,
      properties: {
        interface: {
          default: 'lab',
          enum: ['lab', 'notebook'],
          title: 'Interface',
          type: 'string',
        },
        idle_minutes: {
          default: 30,
          maximum: 120,
          minimum: 1,
          title: 'Idle Minutes',
          type: 'integer',
        },
      },
      title: 'Jupyter',
      type: 'object',
    },
  },
]

export const INITIAL_SESSIONS: Session[] = [
  {
    id: 'sess_l4_01',
    account_id: 'acc_primary',
    task_id: 'task_prev_01',
    ownership: 'pilot',
    status: 'active',
    gpu: 'L4',
    region: 'us-central1',
    metrics: {
      source: 'mock',
      sampled_at: new Date(now).toISOString(),
      gpu_name: 'NVIDIA L4',
      vram_total_mib: 23034,
      vram_used_mib: 17420,
      gpu_percent: 72,
      cpu_percent: 34,
      memory_percent: 42,
      disk_percent: 31,
    },
    rate: {
      source: 'measured',
      cu_per_hour: 1.96,
      observed_at: minsAgo(2),
    },
    estimated_cu: 4.38,
    started_at: minsAgo(134),
    uptime_seconds: 134 * 60,
    claim_by: null,
    stop_at: minsFromNow(106),
    ended_at: null,
    watchdog: 'armed',
    access: 'private_tunnel',
  },
  {
    id: 'sess_ext_02',
    account_id: 'acc_primary',
    task_id: null,
    ownership: 'external',
    status: 'active',
    gpu: 'T4',
    region: null,
    metrics: {
      source: 'operator_ssh',
      sampled_at: minsAgo(8),
      gpu_name: 'Tesla T4',
      vram_total_mib: 15360,
      vram_used_mib: 4096,
      gpu_percent: 24,
      cpu_percent: 18,
      memory_percent: 31,
      disk_percent: 22,
    },
    rate: {
      source: 'unavailable',
      cu_per_hour: null,
      observed_at: null,
    },
    estimated_cu: null,
    started_at: minsAgo(42),
    uptime_seconds: 42 * 60,
    claim_by: null,
    stop_at: null,
    ended_at: null,
    watchdog: 'unavailable',
    access: 'unavailable',
  },
]

export const INITIAL_SESSION_LOGS: Record<string, Log[]> = {
  sess_l4_01: [
    {
      id: 'log_s1',
      resource_id: 'sess_l4_01',
      at: minsAgo(134),
      level: 'info',
      message: 'Runtime allocated in us-central1 · NVIDIA L4 (23034 MiB)',
      gpu: 'L4',
      code: null,
    },
    {
      id: 'log_s2',
      resource_id: 'sess_l4_01',
      at: minsAgo(132),
      level: 'info',
      message: 'Session claimed by operator; watchdog armed for stop_at deadline',
      gpu: 'L4',
      code: null,
    },
    {
      id: 'log_s3',
      resource_id: 'sess_l4_01',
      at: minsAgo(2),
      level: 'info',
      message: 'Telemetry snapshot sampled: GPU 72%, VRAM 17420/23034 MiB, measured rate 1.96 CU/h',
      gpu: 'L4',
      code: null,
    },
  ],
  sess_ext_02: [
    {
      id: 'log_e1',
      resource_id: 'sess_ext_02',
      at: minsAgo(42),
      level: 'warning',
      message: 'External runtime detected outside Colab Pilot ownership; controls are read-only',
      gpu: 'T4',
      code: null,
    },
  ],
}

export const INITIAL_TEMPLATES: Template[] = [
  {
    id: 'tpl_clean_default',
    name: '纯净 GPU 运行时（默认）',
    kind: 'clean',
    parameters: {},
    plugin: null,
    is_default: true,
    updated_at: hoursAgo(8),
  },
  {
    id: 'tpl_comfyui_flux',
    name: 'ComfyUI · FLUX.1-dev FP8',
    kind: 'comfyui',
    parameters: {
      precision: 'fp16',
      low_vram: false,
    },
    plugin: null,
    is_default: false,
    updated_at: hoursAgo(24),
  },
  {
    id: 'tpl_minimax_h3',
    name: 'MiniMax H3 Video Studio',
    kind: 'minimax_h3',
    parameters: {
      preset: 'minimax-h3-studio',
    },
    plugin: null,
    is_default: false,
    updated_at: hoursAgo(48),
  },
  {
    id: 'tpl_llama_72b',
    name: 'llama.cpp · Qwen2.5-72B Q4_K_M',
    kind: 'llama_cpp',
    parameters: {
      model_file: 'Qwen2.5-72B-Instruct-Q4_K_M.gguf',
      context_size: 16384,
      gpu_layers: 99,
    },
    plugin: null,
    is_default: false,
    updated_at: hoursAgo(72),
  },
  {
    id: 'tpl_jupyter',
    name: 'Jupyter Notebook 实验环境',
    kind: 'jupyter',
    parameters: {
      interface: 'lab',
      idle_minutes: 30,
    },
    plugin: null,
    is_default: false,
    updated_at: hoursAgo(96),
  },
]

export const INITIAL_DEPLOYMENTS: Deployment[] = [
  {
    id: 'dep_01',
    session_id: 'sess_l4_01',
    template_id: 'tpl_clean_default',
    configuration: {
      name: '纯净 GPU 运行时（默认）',
      kind: 'clean',
      parameters: {},
      plugin: null,
    },
    status: 'succeeded',
    stages: [
      { name: 'acquire_runtime', status: 'succeeded', started_at: minsAgo(133), finished_at: minsAgo(133), error: null },
      { name: 'check_hardware', status: 'succeeded', started_at: minsAgo(133), finished_at: minsAgo(133), error: null },
      { name: 'install_dependencies', status: 'skipped', started_at: null, finished_at: null, error: null },
      { name: 'download_model', status: 'skipped', started_at: null, finished_at: null, error: null },
      { name: 'start_service', status: 'skipped', started_at: null, finished_at: null, error: null },
      { name: 'health_check', status: 'skipped', started_at: null, finished_at: null, error: null },
      { name: 'complete', status: 'succeeded', started_at: minsAgo(132), finished_at: minsAgo(132), error: null },
    ],
    created_at: minsAgo(133),
    finished_at: minsAgo(132),
    error: null,
  },
]

export const INITIAL_DEPLOYMENT_LOGS: Record<string, Log[]> = {
  dep_01: [
    {
      id: 'dlog_1',
      resource_id: 'dep_01',
      at: minsAgo(133),
      level: 'info',
      message: 'Verified runtime hardware: NVIDIA L4 (23034 MiB VRAM)',
      gpu: 'L4',
      code: null,
    },
    {
      id: 'dlog_2',
      resource_id: 'dep_01',
      at: minsAgo(132),
      level: 'info',
      message: 'Clean runtime verified and ready for private tunnel forwarding',
      gpu: 'L4',
      code: null,
    },
  ],
}

export const INITIAL_TASKS: Task[] = []
export const INITIAL_TASK_LOGS: Record<string, Log[]> = {}

export const INITIAL_HISTORY: HistoryItem[] = [
  {
    task: {
      id: 'task_hist_01',
      account_id: 'acc_primary',
      policy: INITIAL_SETTINGS.policy,
      template_id: 'tpl_clean_default',
      status: 'succeeded',
      created_at: hoursAgo(8),
      deadline: hoursAgo(6),
      next_attempt_at: null,
      attempts: 2,
      current_gpu: 'L4',
      session_id: 'sess_hist_01',
      error: null,
      finished_at: hoursAgo(7.9),
    },
    session: {
      id: 'sess_hist_01',
      account_id: 'acc_primary',
      task_id: 'task_hist_01',
      ownership: 'pilot',
      status: 'released',
      gpu: 'L4',
      region: 'us-central1',
      metrics: {
        sampled_at: hoursAgo(5),
        gpu_name: 'NVIDIA L4',
        vram_total_mib: 23034,
        vram_used_mib: 16200,
        gpu_percent: 68,
        cpu_percent: 29,
        memory_percent: 40,
        disk_percent: 28,
      },
      rate: { source: 'measured', cu_per_hour: 1.95, observed_at: hoursAgo(5) },
      estimated_cu: 5.85,
      started_at: hoursAgo(7.9),
      uptime_seconds: 10800,
      claim_by: null,
      stop_at: hoursAgo(4.9),
      ended_at: hoursAgo(4.9),
      watchdog: 'armed',
      access: 'private_tunnel',
    },
    wait_seconds: 74,
    measured_cu: 5.82,
  },
  {
    task: {
      id: 'task_hist_02',
      account_id: 'acc_primary',
      policy: {
        ...INITIAL_SETTINGS.policy,
        priority: [{ gpu: 'A100', min_vram_mib: 80000 }],
      },
      template_id: 'tpl_llama_72b',
      status: 'succeeded',
      created_at: hoursAgo(20),
      deadline: hoursAgo(18),
      next_attempt_at: null,
      attempts: 5,
      current_gpu: 'A100',
      session_id: 'sess_hist_02',
      error: null,
      finished_at: hoursAgo(19.9),
    },
    session: {
      id: 'sess_hist_02',
      account_id: 'acc_primary',
      task_id: 'task_hist_02',
      ownership: 'pilot',
      status: 'released',
      gpu: 'A100',
      region: 'us-east4',
      metrics: {
        sampled_at: hoursAgo(18),
        gpu_name: 'NVIDIA A100-SXM4-80GB',
        vram_total_mib: 81920,
        vram_used_mib: 62100,
        gpu_percent: 86,
        cpu_percent: 32,
        memory_percent: 51,
        disk_percent: 44,
      },
      rate: { source: 'measured', cu_per_hour: 6.72, observed_at: hoursAgo(18) },
      estimated_cu: 13.44,
      started_at: hoursAgo(19.9),
      uptime_seconds: 7200,
      claim_by: null,
      stop_at: hoursAgo(17.9),
      ended_at: hoursAgo(17.9),
      watchdog: 'armed',
      access: 'private_tunnel',
    },
    wait_seconds: 312,
    measured_cu: 13.38,
  },
  {
    task: {
      id: 'task_hist_03',
      account_id: 'acc_primary',
      policy: {
        ...INITIAL_SETTINGS.policy,
        priority: [{ gpu: 'H100', min_vram_mib: 0 }],
      },
      template_id: null,
      status: 'timed_out',
      created_at: hoursAgo(32),
      deadline: hoursAgo(30),
      next_attempt_at: null,
      attempts: 42,
      current_gpu: 'H100',
      session_id: null,
      error: {
        code: 'capacity_exhausted',
        message: 'H100 capacity exhausted before deadline',
        request_id: 'req_hist_03',
      },
      finished_at: hoursAgo(30),
    },
    session: null,
    wait_seconds: 7200,
    measured_cu: null,
  },
  {
    task: {
      id: 'task_hist_04',
      account_id: 'acc_primary',
      policy: {
        ...INITIAL_SETTINGS.policy,
        priority: [{ gpu: 'T4', min_vram_mib: 0 }],
      },
      template_id: 'tpl_jupyter',
      status: 'succeeded',
      created_at: hoursAgo(46),
      deadline: hoursAgo(44),
      next_attempt_at: null,
      attempts: 1,
      current_gpu: 'T4',
      session_id: 'sess_hist_04',
      error: null,
      finished_at: hoursAgo(45.99),
    },
    session: {
      id: 'sess_hist_04',
      account_id: 'acc_primary',
      task_id: 'task_hist_04',
      ownership: 'pilot',
      status: 'released',
      gpu: 'T4',
      region: 'us-west1',
      metrics: {
        sampled_at: hoursAgo(43),
        gpu_name: 'Tesla T4',
        vram_total_mib: 15360,
        vram_used_mib: 6120,
        gpu_percent: 41,
        cpu_percent: 25,
        memory_percent: 33,
        disk_percent: 21,
      },
      rate: { source: 'measured', cu_per_hour: 1.14, observed_at: hoursAgo(43) },
      estimated_cu: 3.42,
      started_at: hoursAgo(45.99),
      uptime_seconds: 10800,
      claim_by: null,
      stop_at: hoursAgo(42.99),
      ended_at: hoursAgo(42.99),
      watchdog: 'armed',
      access: 'private_tunnel',
    },
    wait_seconds: 24,
    measured_cu: 3.4,
  },
]

export const ANALYTICS_BY_GPU: Bucket[] = [
  { key: 'L4', requests: 118, successes: 102, success_ratio: 0.864, average_wait_seconds: 64, runtime_seconds: 125640, estimated_cu: 69.1, measured_cu: 68.4 },
  { key: 'A100', requests: 86, successes: 54, success_ratio: 0.628, average_wait_seconds: 310, runtime_seconds: 34560, estimated_cu: 65.8, measured_cu: 64.2 },
  { key: 'H100', requests: 39, successes: 15, success_ratio: 0.385, average_wait_seconds: 740, runtime_seconds: 7920, estimated_cu: 29.5, measured_cu: 28.9 },
  { key: 'T4', requests: 142, successes: 134, success_ratio: 0.944, average_wait_seconds: 28, runtime_seconds: 49320, estimated_cu: 16.2, measured_cu: 15.6 },
  { key: 'G4', requests: 28, successes: 20, success_ratio: 0.714, average_wait_seconds: 145, runtime_seconds: 11880, estimated_cu: 7.8, measured_cu: null },
]

export const ANALYTICS_BY_DAY: Bucket[] = Array.from({ length: 14 }, (_, idx) => {
  const d = new Date(now - (13 - idx) * 24 * 3600 * 1000)
  const key = d.toISOString().slice(0, 10)
  const requests = 6 + ((idx * 5) % 9)
  const successes = Math.max(2, Math.round(requests * (0.68 + ((idx * 7) % 25) / 100)))
  const measured = Number((6.2 + ((idx * 13 + 4) % 14) * 1.1).toFixed(2))
  return {
    key,
    requests,
    successes,
    success_ratio: Number((successes / requests).toFixed(3)),
    average_wait_seconds: 90 + ((idx * 29) % 180),
    runtime_seconds: Math.round(measured * 1280),
    estimated_cu: Number((measured * 1.03).toFixed(2)),
    measured_cu: measured,
  }
})

export const ANALYTICS_BY_MONTH: Bucket[] = [
  { key: '2026-07', requests: 62, successes: 49, success_ratio: 0.79, average_wait_seconds: 148, runtime_seconds: 184320, estimated_cu: 145.0, measured_cu: 142.3 },
  { key: '2026-08', requests: 78, successes: 61, success_ratio: 0.782, average_wait_seconds: 165, runtime_seconds: 246600, estimated_cu: 202.1, measured_cu: 198.4 },
  { key: '2026-09', requests: 64, successes: 51, success_ratio: 0.797, average_wait_seconds: 140, runtime_seconds: 205560, estimated_cu: 168.4, measured_cu: 165.0 },
  { key: '2026-10', requests: 89, successes: 68, success_ratio: 0.764, average_wait_seconds: 182, runtime_seconds: 267480, estimated_cu: 229.0, measured_cu: 224.8 },
  { key: '2026-11', requests: 84, successes: 65, success_ratio: 0.774, average_wait_seconds: 171, runtime_seconds: 254880, estimated_cu: 215.5, measured_cu: 211.2 },
  { key: '2026-12', requests: 72, successes: 57, success_ratio: 0.792, average_wait_seconds: 156, runtime_seconds: 224640, estimated_cu: 188.0, measured_cu: 184.6 },
]

export const ANALYTICS_BY_HOUR: Bucket[] = Array.from({ length: 24 }, (_, hour) => {
  const key = String(hour).padStart(2, '0')
  const sparse = hour === 4 || hour === 5 || hour === 7
  const requests = sparse ? 2 : 8 + ((hour * 7 + 3) % 18)
  const rate = hour >= 13 && hour <= 20 ? 0.52 + ((hour * 3) % 15) / 100 : 0.76 + ((hour * 5) % 18) / 100
  const successes = Math.min(requests, Math.round(requests * rate))
  return {
    key,
    requests,
    successes,
    success_ratio: requests > 0 ? Number((successes / requests).toFixed(3)) : null,
    average_wait_seconds: Math.round(60 + (1 - rate) * 420),
    runtime_seconds: successes * 4800,
    estimated_cu: Number((successes * 3.1).toFixed(2)),
    measured_cu: Number((successes * 3.0).toFixed(2)),
  }
})

export const ANALYTICS_BY_WEEKDAY_HOUR: Bucket[] = Array.from({ length: 7 }, (_, dayIdx) => {
  const isoDay = dayIdx + 1 // 1 = Monday .. 7 = Sunday
  return Array.from({ length: 24 }, (_, hour) => {
    const key = `${isoDay}-${String(hour).padStart(2, '0')}`
    const empty = (hour >= 3 && hour <= 4 && isoDay % 2 === 1) || (isoDay === 7 && hour === 6)
    if (empty) {
      return {
        key,
        requests: 0,
        successes: 0,
        success_ratio: null,
        average_wait_seconds: null,
        runtime_seconds: 0,
        estimated_cu: null,
        measured_cu: null,
      }
    }
    const lowSample = isoDay === 6 && (hour === 5 || hour === 7)
    const zeroRateWithSamples = isoDay === 2 && hour === 2
    if (zeroRateWithSamples) {
      return {
        key,
        requests: 6,
        successes: 0,
        success_ratio: 0,
        average_wait_seconds: null,
        runtime_seconds: 0,
        estimated_cu: null,
        measured_cu: null,
      }
    }
    const requests = lowSample ? 2 : 5 + ((isoDay * 11 + hour * 7) % 16)
    const baseRate = hour >= 14 && hour <= 21 ? 0.54 : hour >= 1 && hour <= 9 ? 0.85 : 0.72
    const delta = (((isoDay * 5 + hour * 3) % 19) - 9) / 100
    const ratio = Math.max(0.2, Math.min(0.98, baseRate + delta))
    const successes = Math.min(requests, Math.round(requests * ratio))
    return {
      key,
      requests,
      successes,
      success_ratio: Number((successes / requests).toFixed(3)),
      average_wait_seconds: Math.round(45 + (1 - ratio) * 380),
      runtime_seconds: successes * 3600,
      estimated_cu: Number((successes * 2.4).toFixed(2)),
      measured_cu: Number((successes * 2.35).toFixed(2)),
    }
  })
}).flat()
