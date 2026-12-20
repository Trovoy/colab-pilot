import * as React from 'react'
import { AlertCircle, Fingerprint, KeyRound, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/api/endpoints'
import { Button } from '@/components/ui/Button'
import { Input, Label } from '@/components/ui/Input'
import { IS_MOCK_MODE } from '@/lib/env'
import {
  isWebAuthnSupported,
  parseRequestOptionsFromJSON,
  serializeAssertionCredential,
} from '@/lib/webauthn'
import { useAuthStore } from '@/stores/authStore'

function BrandMarkLarge() {
  return (
    <svg viewBox="0 0 32 32" className="h-9 w-9" aria-hidden="true">
      <rect
        width="32"
        height="32"
        rx="7"
        fill="var(--bg-elevated)"
        stroke="var(--border-default)"
      />
      <path
        d="M9.5 11.25C9.5 10.28 10.28 9.5 11.25 9.5H17.5C18.47 9.5 19.25 10.28 19.25 11.25V13H13V19H19.25V20.75C19.25 21.72 18.47 22.5 17.5 22.5H11.25C10.28 22.5 9.5 21.72 9.5 20.75V11.25Z"
        fill="var(--text-primary)"
      />
      <rect x="17" y="14.5" width="5.5" height="3" rx="0.75" fill="var(--accent)" />
      <circle cx="21" cy="11.25" r="1.25" fill="var(--accent)" />
    </svg>
  )
}

export function LoginScreen() {
  const passkeyRegistered = useAuthStore((s) => s.passkeyRegistered)
  const lastAuthError = useAuthStore((s) => s.lastAuthError)
  const applySessionStatus = useAuthStore((s) => s.applySessionStatus)

  const [token, setToken] = React.useState('')
  const [errorMsg, setErrorMsg] = React.useState<string | null>(null)
  const [tokenLoading, setTokenLoading] = React.useState(false)
  const [passkeyLoading, setPasskeyLoading] = React.useState(false)

  const canUsePasskey = passkeyRegistered && isWebAuthnSupported()
  const displayError = errorMsg ?? lastAuthError

  const handlePasskeyLogin = async () => {
    setErrorMsg(null)
    setPasskeyLoading(true)
    try {
      const optionsJson = await api.getPasskeyLoginOptions()
      const publicKey = parseRequestOptionsFromJSON(optionsJson)
      const cred = (await navigator.credentials.get({
        publicKey,
      })) as PublicKeyCredential | null
      if (!cred) {
        setErrorMsg('已取消 Passkey 验证')
        return
      }
      const serialized = serializeAssertionCredential(cred)
      const status = await api.verifyPasskeyLogin(serialized)
      applySessionStatus(status)
      toast.success('Passkey 登录成功')
    } catch (err) {
      if (err instanceof DOMException && err.name === 'NotAllowedError') {
        setErrorMsg('已取消或超时，请重试 Passkey 验证。')
      } else {
        setErrorMsg(err instanceof Error ? err.message : 'Passkey 登录失败，请重试。')
      }
    } finally {
      setPasskeyLoading(false)
    }
  }

  const handleTokenLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!token.trim()) return
    setErrorMsg(null)
    setTokenLoading(true)
    try {
      const status = await api.loginWithToken(token.trim())
      setToken('')
      applySessionStatus(status)
      toast.success('登录成功，会话 Cookie 有效期 7 天')
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '令牌验证失败，请检查后重试。')
    } finally {
      setTokenLoading(false)
    }
  }

  return (
    <div className="pt-safe pb-safe flex min-h-dvh w-full flex-col items-center justify-center bg-bg-base px-4 py-8 text-text-primary">
      <div className="w-full max-w-[380px] space-y-6">
        <div className="flex flex-col items-center text-center">
          <BrandMarkLarge />
          <h1 className="mt-3.5 text-lg font-semibold tracking-[-0.02em] text-text-primary">
            Colab Pilot
          </h1>
          <p className="mt-1 text-xs text-text-tertiary">
            私人 Google Colab GPU 调度与实例管理平台
          </p>
        </div>

        <div className="rounded-lg border border-border-default bg-bg-surface p-5 shadow-sm space-y-4">
          {displayError ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-md border border-status-danger/30 bg-status-danger-bg px-3 py-2 text-xs text-status-danger"
            >
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{displayError}</span>
            </div>
          ) : null}

          {canUsePasskey ? (
            <>
              <Button
                type="button"
                variant="primary"
                size="lg"
                className="w-full"
                loading={passkeyLoading}
                onClick={() => void handlePasskeyLogin()}
              >
                <Fingerprint className="h-4 w-4" />
                使用 Passkey / 1Password 登录
              </Button>
              <div className="relative flex items-center py-0.5">
                <div className="flex-1 border-t border-border-subtle" />
                <span className="px-2.5 text-[11px] text-text-tertiary">
                  或使用管理端令牌
                </span>
                <div className="flex-1 border-t border-border-subtle" />
              </div>
            </>
          ) : null}

          <form className="space-y-3" onSubmit={(e) => void handleTokenLogin(e)}>
            <div>
              <Label htmlFor="login-operator-token">Operator Token</Label>
              <Input
                id="login-operator-token"
                type="password"
                autoComplete="current-password"
                placeholder="输入管理端访问令牌"
                value={token}
                onChange={(e) => setToken(e.target.value)}
              />
            </div>
            <Button
              type="submit"
              variant={canUsePasskey ? 'secondary' : 'primary'}
              size="lg"
              className="w-full"
              disabled={!token.trim()}
              loading={tokenLoading}
            >
              <KeyRound className="h-4 w-4" />
              登录管理面板
            </Button>
          </form>

          <p className="text-center text-[11px] text-text-tertiary leading-relaxed">
            登录成功后由服务端下发 7 天 HttpOnly 安全会话 Cookie，刷新页面无需重复输入。
          </p>
        </div>
      </div>
    </div>
  )
}

export function AuthGate({
  children,
  enforceGate = !IS_MOCK_MODE,
}: {
  children: React.ReactNode
  enforceGate?: boolean
}) {
  const sessionChecked = useAuthStore((s) => s.sessionChecked)
  const authenticated = useAuthStore((s) => s.authenticated)
  const operatorToken = useAuthStore((s) => s.operatorToken)
  const applySessionStatus = useAuthStore((s) => s.applySessionStatus)
  const markLoggedOut = useAuthStore((s) => s.markLoggedOut)

  React.useEffect(() => {
    if (!enforceGate || sessionChecked) return
    let cancelled = false
    api
      .getAuthSession()
      .then((status) => {
        if (!cancelled) applySessionStatus(status)
      })
      .catch(() => {
        if (!cancelled) markLoggedOut()
      })
    return () => {
      cancelled = true
    }
  }, [enforceGate, sessionChecked, applySessionStatus, markLoggedOut])

  if (!enforceGate) {
    return <>{children}</>
  }

  if (!sessionChecked) {
    return (
      <div className="flex min-h-dvh w-full items-center justify-center bg-bg-base text-text-secondary">
        <div className="flex items-center gap-2 text-xs">
          <Loader2 className="h-4 w-4 animate-spin text-accent" />
          <span>正在验证会话状态...</span>
        </div>
      </div>
    )
  }

  if (!authenticated && !operatorToken) {
    return <LoginScreen />
  }

  return <>{children}</>
}
