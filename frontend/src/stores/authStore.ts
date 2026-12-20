import { create } from 'zustand'
import type { AuthMethod, AuthSessionStatus } from '@/types/api'

/**
 * Operator bearer token is kept STRICTLY in memory (never localStorage).
 * Supports both HttpOnly cookie sessions (v0.6.0) and backwards-compatible Bearer tokens.
 */
interface AuthState {
  operatorToken: string
  authModalOpen: boolean
  lastAuthError: string | null
  sessionChecked: boolean
  authenticated: boolean
  authMethod: AuthMethod
  passkeyRegistered: boolean
  passkeySupported: boolean
  rpId: string | null
  setOperatorToken: (token: string) => void
  clearOperatorToken: (reason?: string) => void
  setAuthModalOpen: (open: boolean) => void
  applySessionStatus: (status: AuthSessionStatus) => void
  markLoggedOut: (reason?: string) => void
}

export const useAuthStore = create<AuthState>((set) => ({
  operatorToken: '',
  authModalOpen: false,
  lastAuthError: null,
  sessionChecked: false,
  authenticated: false,
  authMethod: 'none',
  passkeyRegistered: false,
  passkeySupported: false,
  rpId: null,
  setOperatorToken: (token) => {
    const trimmed = token.trim()
    set({
      operatorToken: trimmed,
      authenticated: Boolean(trimmed),
      authMethod: trimmed ? 'bearer' : 'none',
      sessionChecked: true,
      authModalOpen: false,
      lastAuthError: null,
    })
  },
  clearOperatorToken: (reason) =>
    set({
      operatorToken: '',
      authenticated: false,
      authMethod: 'none',
      sessionChecked: true,
      authModalOpen: false,
      lastAuthError: reason ?? null,
    }),
  setAuthModalOpen: (open) => set({ authModalOpen: open }),
  applySessionStatus: (status) =>
    set((state) => ({
      sessionChecked: true,
      authenticated: status.authenticated,
      authMethod: status.method,
      passkeyRegistered: status.passkey_registered,
      passkeySupported: status.passkey_supported,
      rpId: status.rp_id,
      lastAuthError: status.authenticated ? null : state.lastAuthError,
    })),
  markLoggedOut: (reason) =>
    set({
      operatorToken: '',
      authenticated: false,
      authMethod: 'none',
      sessionChecked: true,
      authModalOpen: false,
      lastAuthError: reason ?? null,
    }),
}))
