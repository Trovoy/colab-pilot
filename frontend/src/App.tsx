import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Toaster } from 'sonner'
import { AuthGate } from '@/components/auth/LoginGate'
import { AppShell } from '@/components/layout/AppShell'
import { AccountPage } from '@/pages/AccountPage'
import { AnalyticsPage } from '@/pages/AnalyticsPage'
import { DashboardPage } from '@/pages/DashboardPage'
import { DeployPage } from '@/pages/DeployPage'
import { HistoryPage } from '@/pages/HistoryPage'
import { SchedulerPage } from '@/pages/SchedulerPage'
import { SessionsPage } from '@/pages/SessionsPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { TelegramPage } from '@/pages/TelegramPage'
import { TemplatesPage } from '@/pages/TemplatesPage'
import { useUiStore } from '@/stores/uiStore'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/scheduler" element={<SchedulerPage />} />
        <Route path="/sessions" element={<SessionsPage />} />
        <Route path="/deploy" element={<DeployPage />} />
        <Route path="/templates" element={<TemplatesPage />} />
        <Route path="/history" element={<HistoryPage />} />
        <Route path="/analytics" element={<AnalyticsPage />} />
        <Route path="/telegram" element={<TelegramPage />} />
        <Route path="/account" element={<AccountPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}

export function App() {
  const theme = useUiStore((s) => s.theme)

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthGate>
          <AppRoutes />
        </AuthGate>
      </BrowserRouter>
      <Toaster
        position="top-right"
        theme={theme === 'light' ? 'light' : 'dark'}
        toastOptions={{
          style: {
            background: 'var(--bg-elevated)',
            border: '1px solid var(--border-default)',
            color: 'var(--text-primary)',
            fontSize: '12px',
          },
        }}
      />
    </QueryClientProvider>
  )
}
