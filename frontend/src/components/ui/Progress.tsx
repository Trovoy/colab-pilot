import { cn } from '@/lib/utils'

interface ProgressBarProps {
  value: number // 0..100
  tone?: 'accent' | 'info' | 'warn' | 'danger'
  className?: string
  heightClass?: string
}

const TONE_MAP = {
  accent: 'bg-accent',
  info: 'bg-status-info',
  warn: 'bg-status-warn',
  danger: 'bg-status-danger',
}

export function ProgressBar({
  value,
  tone = 'accent',
  className,
  heightClass = 'h-1.5',
}: ProgressBarProps) {
  const clamped = Math.max(0, Math.min(100, value))
  const resolvedTone =
    tone === 'accent' && clamped >= 90
      ? 'danger'
      : tone === 'accent' && clamped >= 75
        ? 'warn'
        : tone

  return (
    <div
      className={cn(
        'w-full overflow-hidden rounded-full bg-bg-elevated',
        heightClass,
        className,
      )}
      role="progressbar"
      aria-valuenow={Math.round(clamped)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div
        className={cn('h-full rounded-full transition-all duration-300', TONE_MAP[resolvedTone])}
        style={{ width: `${clamped}%` }}
      />
    </div>
  )
}
