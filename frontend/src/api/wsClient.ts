import type { QueryClient } from '@tanstack/react-query'
import { getWsUrl, IS_MOCK_MODE } from '@/lib/env'
import { useAuthStore } from '@/stores/authStore'
import { useUiStore } from '@/stores/uiStore'
import type { Log, Page, WsEventFrame, WsReadyFrame } from '@/types/api'
import { queryKeys } from './endpoints'
import { mockEngine } from './mock/mockEngine'

/**
 * Conforms strictly to contracts/websocket.md (Event stream v0.1.0):
 * - First client frame: {"type":"authenticate","token":"<operator token>","after"?: number}
 * - Never sends token in URL or subprotocol
 * - Tracks global sequence, ignores duplicates, resyncs on gap or resync_required
 * - Jittered backoff 1s..30s; does NOT auto-retry 4401 (auth failure) or 4403 (origin denial)
 */
class RealtimeClient {
  private ws: WebSocket | null = null
  private reconnectAttempt = 0
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private mockUnsub: (() => void) | null = null
  private queryClient: QueryClient | null = null
  private active = false
  private lastSequence: number | null = null

  connect(queryClient: QueryClient) {
    this.queryClient = queryClient
    if (this.active) return
    this.active = true

    if (IS_MOCK_MODE) {
      useUiStore.getState().setWsState('connected')
      useUiStore.getState().markSynced()
      this.mockUnsub = mockEngine.subscribeWs((event) => this.handleEvent(event))
      return
    }

    this.openSocket()
  }

  reconnectNow() {
    if (!this.active || IS_MOCK_MODE) return
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    this.reconnectAttempt = 0
    if (this.ws) {
      this.ws.close()
      this.ws = null
    }
    this.openSocket()
  }

  disconnect() {
    this.active = false
    if (this.mockUnsub) {
      this.mockUnsub()
      this.mockUnsub = null
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    if (this.ws) {
      this.ws.close()
      this.ws = null
    }
  }

  private openSocket() {
    if (!this.active) return
    const { operatorToken, authenticated } = useAuthStore.getState()
    if (!operatorToken && !authenticated) {
      useUiStore.getState().setWsState('disconnected')
      return
    }

    try {
      const ws = new WebSocket(getWsUrl())
      this.ws = ws

      ws.onopen = () => {
        const authFrame:
          | { type: 'authenticate'; token: string; after?: number }
          | { type: 'authenticate'; use_cookie: true; after?: number } = operatorToken
          ? { type: 'authenticate', token: operatorToken }
          : { type: 'authenticate', use_cookie: true }
        if (this.lastSequence !== null) {
          authFrame.after = this.lastSequence
        }
        ws.send(JSON.stringify(authFrame))
      }

      ws.onmessage = (msg) => {
        try {
          const parsed = JSON.parse(String(msg.data)) as WsReadyFrame | WsEventFrame
          if ('type' in parsed && parsed.type === 'ready') {
            this.reconnectAttempt = 0
            useUiStore.getState().setWsState('connected')
            useUiStore.getState().markSynced()
            if (this.lastSequence === null || this.lastSequence > parsed.latest) {
              this.lastSequence = parsed.latest
              void this.queryClient?.invalidateQueries()
            }
            return
          }
          this.handleEvent(parsed as WsEventFrame)
        } catch {
          // ignore malformed frames
        }
      }

      ws.onclose = (ev) => {
        this.ws = null
        if (!this.active) return
        if (ev.code === 4401 || ev.code === 4403) {
          useUiStore.getState().setWsState('auth_failed')
          if (ev.code === 4401) {
            useAuthStore.getState().clearOperatorToken('WebSocket 认证失败 (4401)，请检查 Operator Token。')
          }
          return
        }
        useUiStore.getState().setWsState('reconnecting')
        this.scheduleReconnect()
      }

      ws.onerror = () => {
        ws.close()
      }
    } catch {
      useUiStore.getState().setWsState('disconnected')
      this.scheduleReconnect()
    }
  }

  private scheduleReconnect() {
    if (!this.active) return
    const base = Math.min(30_000, 1000 * Math.pow(2, this.reconnectAttempt))
    const jitter = base * (0.8 + Math.random() * 0.4)
    this.reconnectAttempt += 1
    this.reconnectTimer = setTimeout(() => {
      this.openSocket()
    }, Math.round(jitter))
  }

  private handleEvent(event: WsEventFrame) {
    const qc = this.queryClient
    if (!qc) return

    if (this.lastSequence !== null) {
      if (event.sequence <= this.lastSequence) {
        return // ignore duplicate
      }
      if (event.sequence > this.lastSequence + 1) {
        this.lastSequence = event.sequence
        void qc.invalidateQueries()
        return
      }
    }
    this.lastSequence = event.sequence
    useUiStore.getState().markSynced(event.at)

    const { type, resource_id, log } = event

    if (type === 'resync_required') {
      void qc.invalidateQueries()
      return
    }

    if (type === 'log.created' && resource_id && log) {
      const appendUnique = (prev?: Page<Log>) => {
        if (!prev) return prev
        if (prev.items.some((item) => item.id === log.id)) return prev
        return { items: [...prev.items, log], total: prev.total + 1 }
      }
      qc.setQueryData<Page<Log>>(queryKeys.taskLogs(resource_id), appendUnique)
      qc.setQueryData<Page<Log>>(queryKeys.sessionLogs(resource_id), appendUnique)
      qc.setQueryData<Page<Log>>(queryKeys.deploymentLogs(resource_id), appendUnique)
      return
    }

    if (type.startsWith('task.')) {
      void qc.invalidateQueries({ queryKey: queryKeys.tasks })
      void qc.invalidateQueries({ queryKey: ['scheduler-task-attempts'] })
      void qc.invalidateQueries({ queryKey: queryKeys.dashboard })
      if (
        type === 'task.started' ||
        type === 'task.succeeded' ||
        type === 'task.failed' ||
        type === 'task.timed_out'
      ) {
        useUiStore.getState().pushNotification({
          id: `ws-${event.sequence}`,
          title:
            type === 'task.started'
              ? 'GPU 调度已开始'
              : type === 'task.succeeded'
                ? 'GPU 调度申请成功'
                : type === 'task.timed_out'
                  ? 'GPU 调度等待超时'
                  : 'GPU 调度失败',
          body: `任务 ${resource_id ?? ''} 状态更新为 ${type}`,
          severity:
            type === 'task.failed'
              ? 'error'
              : type === 'task.timed_out'
                ? 'warn'
                : 'info',
          createdAt: event.at,
          read: false,
        })
      }
      return
    }

    if (type.startsWith('session.')) {
      void qc.invalidateQueries({ queryKey: queryKeys.sessions })
      void qc.invalidateQueries({ queryKey: queryKeys.dashboard })
      void qc.invalidateQueries({ queryKey: ['history'] })
      if (type === 'session.released') {
        void qc.invalidateQueries({ queryKey: queryKeys.deployments })
        void qc.invalidateQueries({ queryKey: queryKeys.lastDeployment })
      }
      if (
        type === 'session.stopping' ||
        type === 'session.disconnected' ||
        type === 'session.released'
      ) {
        useUiStore.getState().pushNotification({
          id: `ws-${event.sequence}`,
          title:
            type === 'session.stopping'
              ? '运行实例正在停止'
              : type === 'session.disconnected'
                ? '运行实例连接断开'
                : '运行实例已释放',
          body: `实例 ${resource_id ?? ''} 状态更新为 ${type}`,
          severity: type === 'session.disconnected' ? 'warn' : 'info',
          createdAt: event.at,
          read: false,
        })
      }
      return
    }

    if (type.startsWith('deployment.')) {
      void qc.invalidateQueries({ queryKey: queryKeys.deployments })
      void qc.invalidateQueries({ queryKey: queryKeys.lastDeployment })
      void qc.invalidateQueries({ queryKey: queryKeys.dashboard })
      if (type === 'deployment.failed' || type === 'deployment.cancelled') {
        void qc.invalidateQueries({ queryKey: queryKeys.sessions })
      }
      if (
        type === 'deployment.started' ||
        type === 'deployment.succeeded' ||
        type === 'deployment.failed' ||
        type === 'deployment.cancelled'
      ) {
        useUiStore.getState().pushNotification({
          id: `ws-${event.sequence}`,
          title:
            type === 'deployment.started'
              ? '应用部署已开始'
              : type === 'deployment.succeeded'
                ? '应用部署完成'
                : type === 'deployment.cancelled'
                  ? '应用部署已取消'
                  : '应用部署失败',
          body: `部署 ${resource_id ?? ''} 状态更新为 ${type}`,
          severity:
            type === 'deployment.failed'
              ? 'error'
              : type === 'deployment.cancelled'
                ? 'warn'
                : 'info',
          createdAt: event.at,
          read: false,
        })
      }
      return
    }

    if (type.startsWith('account.')) {
      void qc.invalidateQueries({ queryKey: queryKeys.accounts })
      void qc.invalidateQueries({ queryKey: queryKeys.dashboard })
      if (type === 'account.low_balance' || type === 'account.auth_expired') {
        useUiStore.getState().pushNotification({
          id: `ws-${event.sequence}`,
          title: type === 'account.low_balance' ? '账号 CU 余额偏低' : 'Google 授权已过期',
          body:
            type === 'account.low_balance'
              ? `账号 ${resource_id ?? ''} 余额低于保护阈值`
              : `账号 ${resource_id ?? ''} 需要重新完成 Google OAuth 授权`,
          severity: type === 'account.auth_expired' ? 'error' : 'warn',
          createdAt: event.at,
          read: false,
        })
      }
      return
    }

    if (type === 'template.updated') {
      void qc.invalidateQueries({ queryKey: queryKeys.templates })
      return
    }

    if (type === 'settings.updated') {
      void qc.invalidateQueries({ queryKey: queryKeys.settings })
    }
  }
}

export const realtimeClient = new RealtimeClient()
