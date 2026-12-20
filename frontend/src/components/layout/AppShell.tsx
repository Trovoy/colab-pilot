import * as React from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Outlet } from 'react-router-dom'
import { realtimeClient } from '@/api/wsClient'
import { MobileBottomNav, MobileDrawer } from './MobileNav'
import { Sidebar } from './Sidebar'
import { TopHeader } from './TopHeader'

export function AppShell() {
  const queryClient = useQueryClient()

  React.useEffect(() => {
    realtimeClient.connect(queryClient)
    return () => {
      realtimeClient.disconnect()
    }
  }, [queryClient])

  return (
    <div className="flex min-h-dvh w-full bg-bg-base text-text-primary">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopHeader />
        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-5 pb-24 sm:px-6 sm:py-6 lg:px-8 lg:py-6 lg:pb-8">
          <Outlet />
        </main>
      </div>
      <MobileBottomNav />
      <MobileDrawer />
    </div>
  )
}
