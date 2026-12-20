import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { Policy, ScalarParamValue } from '@/types/api'

const SENSITIVE_KEY_PATTERN = /(token|secret|password|passwd|api[_-]?key|oauth|credential|cookie|code)/i

/**
 * Strips any key that could hold credentials before saving non-sensitive drafts to localStorage.
 */
export function sanitizeNonSensitiveParams(
  params: Record<string, ScalarParamValue>,
): Record<string, ScalarParamValue> {
  const clean: Record<string, ScalarParamValue> = {}
  for (const [key, value] of Object.entries(params)) {
    if (!SENSITIVE_KEY_PATTERN.test(key)) {
      clean[key] = value
    }
  }
  return clean
}

export interface SchedulerFormDraft {
  mode: 'single' | 'priority'
  accountId: string
  templateId: string | null
  policy: Policy
}

export const DEFAULT_POLICY: Policy = {
  priority: [
    { gpu: 'L4', min_vram_mib: 0 },
    { gpu: 'A100', min_vram_mib: 80000 },
    { gpu: 'H100', min_vram_mib: 0 },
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
}

export const DEFAULT_SCHEDULER_DRAFT: SchedulerFormDraft = {
  mode: 'priority',
  accountId: '',
  templateId: null,
  policy: DEFAULT_POLICY,
}

interface DraftState {
  schedulerDraft: SchedulerFormDraft
  lastSubmittedScheduler: SchedulerFormDraft | null
  deploySelectedSessionId: string
  deploySelectedTemplateId: string
  draftUpdatedAt: string | null
  updateSchedulerDraft: (patch: Partial<SchedulerFormDraft>) => void
  updateSchedulerPolicy: (patch: Partial<Policy>) => void
  setSchedulerDraft: (draft: SchedulerFormDraft) => void
  recordLastSubmittedScheduler: (draft: SchedulerFormDraft) => void
  setDeploySelection: (patch: { sessionId?: string; templateId?: string }) => void
}

export const useDraftStore = create<DraftState>()(
  persist(
    (set) => ({
      schedulerDraft: DEFAULT_SCHEDULER_DRAFT,
      lastSubmittedScheduler: null,
      deploySelectedSessionId: '',
      deploySelectedTemplateId: '',
      draftUpdatedAt: null,
      updateSchedulerDraft: (patch) =>
        set((state) => ({
          schedulerDraft: { ...state.schedulerDraft, ...patch },
          draftUpdatedAt: new Date().toISOString(),
        })),
      updateSchedulerPolicy: (patch) =>
        set((state) => ({
          schedulerDraft: {
            ...state.schedulerDraft,
            policy: { ...state.schedulerDraft.policy, ...patch },
          },
          draftUpdatedAt: new Date().toISOString(),
        })),
      setSchedulerDraft: (draft) =>
        set({
          schedulerDraft: draft,
          draftUpdatedAt: new Date().toISOString(),
        }),
      recordLastSubmittedScheduler: (draft) =>
        set({
          lastSubmittedScheduler: draft,
          schedulerDraft: draft,
          draftUpdatedAt: new Date().toISOString(),
        }),
      setDeploySelection: (patch) =>
        set((state) => ({
          deploySelectedSessionId:
            patch.sessionId !== undefined ? patch.sessionId : state.deploySelectedSessionId,
          deploySelectedTemplateId:
            patch.templateId !== undefined ? patch.templateId : state.deploySelectedTemplateId,
          draftUpdatedAt: new Date().toISOString(),
        })),
    }),
    {
      name: 'colab-pilot-non-sensitive-drafts-v3',
    },
  ),
)
