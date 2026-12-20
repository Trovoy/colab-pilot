import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { api } from '@/api/endpoints'
import { AppRoutes } from '@/App'
import { AuthGate } from '@/components/auth/LoginGate'
import { useAuthStore } from '@/stores/authStore'
import { sanitizeNonSensitiveParams } from '@/stores/draftStore'
import { useUiStore } from '@/stores/uiStore'

function renderAt(route: string) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('Colab Pilot Frontend (Contract v0.2.0)', () => {
  it('strips sensitive keys from non-sensitive draft sanitizer', () => {
    const cleaned = sanitizeNonSensitiveParams({
      model: 'flux-1-dev-fp8',
      port: 8188,
      oauthToken: 'secret-token',
      api_key: 'sk-123',
      code: 'oauth-code',
      botPassword: 'pwd',
    })
    expect(cleaned).toEqual({
      model: 'flux-1-dev-fp8',
      port: 8188,
    })
  })

  it('renders Dashboard with remaining CU and quick actions', async () => {
    renderAt('/')
    expect(await screen.findByText('剩余 CU')).toBeInTheDocument()
    expect(screen.getByText('快速申请 GPU')).toBeInTheDocument()
    expect(screen.getByText('快速部署应用')).toBeInTheDocument()
  })

  it('runs v0.5.0 scheduler preflight without creating a task and displays task attempts', async () => {
    const user = userEvent.setup()
    const preflightSpy = vi.spyOn(api, 'preflightScheduler')
    const createSpy = vi.spyOn(api, 'createTask')

    renderAt('/scheduler')

    expect((await screen.findAllByText('NVIDIA T4')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('NVIDIA L4').length).toBeGreaterThan(0)
    expect(screen.getAllByText('NVIDIA G4').length).toBeGreaterThan(0)
    expect(screen.getAllByText('NVIDIA A100').length).toBeGreaterThan(0)
    expect(screen.getAllByText('NVIDIA H100').length).toBeGreaterThan(0)

    // Preflight must NOT trigger createTask
    const preflightBtn = screen.getByRole('button', { name: /预检调度/ })
    await user.click(preflightBtn)

    expect(await screen.findByText(/预检结果/)).toBeInTheDocument()
    expect(screen.getByText('允许提交')).toBeInTheDocument()
    expect(preflightSpy).toHaveBeenCalledTimes(1)
    expect(createSpy).not.toHaveBeenCalled()

    // Now start task explicitly and confirm attempts table renders
    const startBtn = screen.getByRole('button', { name: /开始自动调度申请 GPU/ })
    await user.click(startBtn)

    await waitFor(() => {
      expect(screen.getByText('当前调度任务')).toBeInTheDocument()
      expect(screen.getByText('尝试次数')).toBeInTheDocument()
      expect(screen.getByText('下次重试倒计时')).toBeInTheDocument()
      expect(screen.getByText(/各次尝试记录/)).toBeInTheDocument()
    })

    preflightSpy.mockRestore()
    createSpy.mockRestore()
  })

  it('shows destructive data-loss warning before stopping a pilot session', async () => {
    const user = userEvent.setup()
    renderAt('/sessions')

    const stopBtn = await screen.findByRole('button', { name: /停止实例/ })
    await user.click(stopBtn)

    expect(
      await screen.findByText(/未保存至 Google Drive 或外部存储的临时数据可能永久丢失/),
    ).toBeInTheDocument()
  })

  it('displays v0.4.0 Metrics.source, keeps operator_ssh external sessions read-only, and flags stale readings', async () => {
    const user = userEvent.setup()
    renderAt('/sessions')

    // Pilot mock session displays mock source badge
    expect(await screen.findByText('模拟采样 (mock)')).toBeInTheDocument()

    // Switch to external session with operator_ssh and stale sampled_at (8 mins ago)
    const extRows = screen.getAllByText('sess_ext_02')
    await user.click(extRows[0])

    expect(
      await screen.findByText('手动 SSH 映射 (operator_ssh · 仅展示)'),
    ).toBeInTheDocument()
    expect(
      await screen.findByText(/以下读数为历史快照（采样时间已超过 60 秒，非实时值）/),
    ).toBeInTheDocument()
    // Must remain strictly read-only (no Stop button)
    expect(screen.queryByRole('button', { name: /停止实例/ })).not.toBeInTheDocument()
  })

  it('renders 7x24 multi-color heatmap using browser timezone with percentage labels, non-faded low-sample indicator, and GPU filter', async () => {
    const user = userEvent.setup()
    const analyticsSpy = vi.spyOn(api, 'getAnalytics')
    const expectedTz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Taipei'

    renderAt('/analytics')
    expect(
      await screen.findByText(`7×24 小时申请成功率热力图（${expectedTz}）`),
    ).toBeInTheDocument()

    // Legend thresholds are clearly shown
    expect(screen.getByText('1–39%')).toBeInTheDocument()
    expect(screen.getByText('40–69%')).toBeInTheDocument()
    expect(screen.getByText('70–99%')).toBeInTheDocument()
    expect(screen.getAllByText('100%').length).toBeGreaterThan(0)

    // Verify heatmap requested attempts + browser timezone without gpu filter initially
    expect(analyticsSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        group_by: 'weekday_hour',
        limit: 168,
        metric: 'attempts',
        timezone: expectedTz,
        gpu: undefined,
      }),
    )

    // 0 requests -> hatched class and empty text
    const emptyCell = screen.getByLabelText(`周一 ${expectedTz} 03:00 无样本`)
    expect(emptyCell.className).toContain('heat-insufficient-cell')
    expect(emptyCell).toHaveTextContent('')

    // 1-4 requests -> dashed border indicator, NOT hatched, text NOT faded (no opacity: 0.45)
    const lowSampleCell = screen.getByLabelText(new RegExp(`周六 .* 05:00.*样本少`))
    expect(lowSampleCell.className).not.toContain('heat-insufficient-cell')
    expect(lowSampleCell.className).toContain('border-dashed')
    expect(lowSampleCell.style.opacity).toBe('')
    expect(lowSampleCell.textContent).toMatch(/^\d+%$/)

    // 0% success rate with >=5 samples -> displays "0%" and is colored (NOT hatched)
    const zeroRateCell = screen.getByLabelText(new RegExp(`周二 .* 02:00 成功率 0%`))
    expect(zeroRateCell.className).not.toContain('heat-insufficient-cell')
    expect(zeroRateCell).toHaveTextContent('0%')

    // Switching GPU filter triggers request with gpu='L4'
    const gpuSelect = screen.getByLabelText('热力图 GPU 筛选')
    await user.selectOptions(gpuSelect, 'L4')

    await waitFor(() => {
      expect(analyticsSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          group_by: 'weekday_hour',
          limit: 168,
          metric: 'attempts',
          timezone: expectedTz,
          gpu: 'L4',
        }),
      )
    })

    analyticsSpy.mockRestore()
  })

  it('shows v0.3.0 template plan as plain text, allows mock ComfyUI deploy + cancel, keeps MiniMax H3 draft-only', async () => {
    const user = userEvent.setup()
    const cancelSpy = vi.spyOn(api, 'cancelDeployment')

    renderAt('/deploy')

    // Clean initial snapshot shows skipped distinctly from succeeded
    expect(await screen.findByText('部署分阶段进度与实时日志')).toBeInTheDocument()
    expect(screen.getAllByText('已跳过').length).toBeGreaterThan(0)
    expect(screen.getAllByText('已完成').length).toBeGreaterThan(0)

    // MiniMax H3 remains draft-only (deployable=false, blocked by plugin_untrusted)
    const h3Btn = screen.getByRole('button', { name: /MiniMax H3 Video Studio/ })
    await user.click(h3Btn)
    expect(await screen.findByRole('button', { name: '当前不可部署' })).toBeDisabled()
    expect(await screen.findByText(/plugin_untrusted/)).toBeInTheDocument()

    // ComfyUI is deployable in simulation mode & renders loopback service as plain text (no <a> link)
    const comfyBtn = screen.getByRole('button', { name: /ComfyUI/ })
    await user.click(comfyBtn)

    const serviceText = await screen.findByText('127.0.0.1:8188')
    expect(serviceText.closest('a')).toBeNull()
    expect(screen.getByText('仅模拟预览 (simulation_only)')).toBeInTheDocument()

    // Start simulated ComfyUI deployment -> enters running -> explicit cancel with warning
    const deployBtn = screen.getByRole('button', { name: /开始模拟部署/ })
    expect(deployBtn).toBeEnabled()
    await user.click(deployBtn)

    const cancelBtn = await screen.findByRole('button', { name: '取消部署' })
    await user.click(cancelBtn)
    expect(
      await screen.findByText(/取消部署后，当前关联的 GPU 运行实例仍保持运行状态/),
    ).toBeInTheDocument()

    const confirmCancelBtn = screen.getByRole('button', { name: '确认取消部署' })
    await user.click(confirmCancelBtn)

    await waitFor(() => {
      expect(cancelSpy).toHaveBeenCalledTimes(1)
    })
    cancelSpy.mockRestore()
  })

  it('does not auto-trigger Telegram test on mount and sends only on explicit click', async () => {
    const user = userEvent.setup()
    const testSpy = vi
      .spyOn(api, 'testTelegram')
      .mockResolvedValue({ id: 'mock-intercepted', ok: true })
    const updateSpy = vi.spyOn(api, 'updateTelegram')

    renderAt('/telegram')
    expect(await screen.findByText('通知事件独立配置 (12 项)')).toBeInTheDocument()

    // Never auto-called on mount
    expect(testSpy).not.toHaveBeenCalled()

    // Toggle one notification event -> preserves enabled=true
    const taskStartedSwitch = screen.getByRole('switch', { name: '开始 GPU 调度' })
    await user.click(taskStartedSwitch)
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          enabled: true,
          events: { 'task.started': false },
        }),
      )
    })

    // Explicit click triggers testTelegram once (intercepted)
    const testBtn = screen.getByRole('button', { name: /发送测试消息/ })
    await user.click(testBtn)
    await waitFor(() => {
      expect(testSpy).toHaveBeenCalledTimes(1)
    })

    testSpy.mockRestore()
    updateSpy.mockRestore()
  })

  it('enforces full-screen LoginGate without leaking sidebar or dashboard when unauthenticated', async () => {
    const user = userEvent.setup()
    useAuthStore.setState({
      operatorToken: '',
      authenticated: false,
      authMethod: 'none',
      sessionChecked: false,
      passkeyRegistered: false,
      passkeySupported: true,
      lastAuthError: null,
    })

    const sessionSpy = vi.spyOn(api, 'getAuthSession').mockResolvedValue({
      authenticated: false,
      method: 'none',
      passkey_registered: true,
      passkey_supported: true,
      rp_id: 'colab.example.com',
    })
    const loginSpy = vi.spyOn(api, 'loginWithToken').mockResolvedValue({
      authenticated: true,
      method: 'cookie',
      passkey_registered: true,
      passkey_supported: true,
      rp_id: 'colab.example.com',
    })

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/']}>
          <AuthGate enforceGate>
            <AppRoutes />
          </AuthGate>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // Full-screen login page only: NO sidebar, NO dashboard content
    expect(await screen.findByLabelText('Operator Token')).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: '主导航栏' })).not.toBeInTheDocument()
    expect(screen.queryByText('剩余 CU')).not.toBeInTheDocument()

    // Log in with Operator Token -> enters dashboard
    await user.type(screen.getByLabelText('Operator Token'), 'secret-operator-token')
    await user.click(screen.getByRole('button', { name: /登录管理面板/ }))

    await waitFor(() => {
      expect(loginSpy).toHaveBeenCalledWith('secret-operator-token')
      expect(screen.getByText('剩余 CU')).toBeInTheDocument()
    })

    sessionSpy.mockRestore()
    loginSpy.mockRestore()
  })

  it('renders Passkey management section on Settings page and preserves setOperatorToken compatibility', async () => {
    useAuthStore.getState().setOperatorToken('compat-token')
    expect(useAuthStore.getState().operatorToken).toBe('compat-token')
    expect(useAuthStore.getState().authenticated).toBe(true)

    renderAt('/settings')
    expect(await screen.findByText('安全与 Passkey 管理')).toBeInTheDocument()
    expect(await screen.findByText('1Password Passkey')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /绑定新 Passkey（支持 1Password）/ }),
    ).toBeInTheDocument()
  })

  it('starts with an empty notification list (no hardcoded fake notifications)', () => {
    expect(useUiStore.getInitialState().notifications).toEqual([])
  })
})
