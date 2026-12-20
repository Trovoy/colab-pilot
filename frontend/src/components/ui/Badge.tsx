import * as React from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const badgeVariants = cva(
  'inline-flex items-center gap-1.5 rounded-[4px] border px-2 py-0.5 text-[11px] font-medium leading-4 whitespace-nowrap',
  {
    variants: {
      tone: {
        active: 'bg-status-active-bg text-status-active border-accent-border',
        info: 'bg-status-info-bg text-status-info border-status-info/25',
        warn: 'bg-status-warn-bg text-status-warn border-status-warn/25',
        danger: 'bg-status-danger-bg text-status-danger border-status-danger/25',
        neutral: 'bg-status-neutral-bg text-text-secondary border-border-default',
      },
    },
    defaultVariants: {
      tone: 'neutral',
    },
  },
)

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {
  dot?: boolean
  pulse?: boolean
}

export function Badge({ className, tone, dot = false, pulse = false, children, ...props }: BadgeProps) {
  return (
    <span className={cn(badgeVariants({ tone }), className)} {...props}>
      {dot ? (
        <span
          className={cn(
            'h-1.5 w-1.5 rounded-full bg-current',
            pulse && 'animate-pulse',
          )}
          aria-hidden="true"
        />
      ) : null}
      {children}
    </span>
  )
}
