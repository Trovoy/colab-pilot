import * as React from 'react'
import { cn } from '@/lib/utils'

interface MetricCardProps {
  label: string
  value: React.ReactNode
  subtext?: React.ReactNode
  icon?: React.ReactNode
  accent?: boolean
  className?: string
}

export function MetricCard({
  label,
  value,
  subtext,
  icon,
  accent = false,
  className,
}: MetricCardProps) {
  return (
    <div
      className={cn(
        'rounded-lg border bg-bg-surface px-4 py-3.5 transition-colors',
        accent ? 'border-accent-border' : 'border-border-subtle',
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-medium tracking-wide text-text-tertiary uppercase">
          {label}
        </span>
        {icon ? <span className="text-text-tertiary">{icon}</span> : null}
      </div>
      <div className="mono-num mt-2 text-xl font-semibold tracking-tight text-text-primary sm:text-2xl">
        {value}
      </div>
      {subtext ? (
        <div className="mt-1.5 text-xs text-text-secondary">{subtext}</div>
      ) : null}
    </div>
  )
}
