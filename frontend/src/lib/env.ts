const rawUseMock = import.meta.env.VITE_USE_MOCK

/**
 * Mock mode is strictly OFF in production builds unless explicitly enabled.
 * In development, controlled via VITE_USE_MOCK=true|false.
 */
export const IS_MOCK_MODE: boolean = import.meta.env.PROD
  ? rawUseMock === 'true'
  : rawUseMock !== 'false'

export const API_BASE_URL: string =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, '') || '/api/v1'

export function getWsUrl(): string {
  const configured = import.meta.env.VITE_WS_URL as string | undefined
  if (configured && configured.trim().length > 0) {
    return configured.trim()
  }
  if (typeof window === 'undefined') {
    return 'ws://localhost:8000/api/v1/ws'
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}${API_BASE_URL}/ws`
}
