import * as React from 'react'
import { Check, Copy, Terminal } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { Log } from '@/types/api'
import { Button } from './Button'

interface LogViewerProps {
  logs: Log[]
  title?: string
  maxHeightClass?: string
  emptyText?: string
  className?: string
}

const LEVEL_STYLES: Record<Log['level'], string> = {
  info: 'text-status-info',
  warning: 'text-status-warn',
  error: 'text-status-danger',
}

export function LogViewer({
  logs,
  title = '实时日志',
  maxHeightClass = 'max-h-64',
  emptyText = '暂无日志输出',
  className,
}: LogViewerProps) {
  const bottomRef = React.useRef<HTMLDivElement>(null)
  const [copied, setCopied] = React.useState(false)

  React.useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [logs.length])

  const handleCopy = async () => {
    const text = logs
      .map(
        (l) =>
          `${new Date(l.at).toLocaleTimeString('zh-CN', { hour12: false })} [${l.level.toUpperCase()}]${l.gpu ? ` [${l.gpu}]` : ''}${l.code ? ` (${l.code})` : ''} ${l.message}`,
      )
      .join('\n')
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      // clipboard unavailable
    }
  }

  return (
    <div
      className={cn(
        'overflow-hidden rounded-lg border border-border-subtle bg-bg-inset',
        className,
      )}
    >
      <div className="flex items-center justify-between border-b border-border-subtle bg-bg-subtle/60 px-3 py-2">
        <div className="flex items-center gap-2 text-xs font-medium text-text-secondary">
          <Terminal className="h-3.5 w-3.5 text-text-tertiary" />
          <span>{title}</span>
          <span className="mono-num text-[11px] text-text-tertiary">({logs.length})</span>
        </div>
        <Button variant="ghost" size="sm" onClick={handleCopy} disabled={logs.length === 0}>
          {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
          {copied ? '已复制' : '复制'}
        </Button>
      </div>
      <div
        className={cn(
          'overflow-y-auto p-3 font-mono text-[11px] leading-5',
          maxHeightClass,
        )}
      >
        {logs.length === 0 ? (
          <p className="py-6 text-center text-text-tertiary">{emptyText}</p>
        ) : (
          <div className="space-y-1">
            {logs.map((entry) => (
              <div key={entry.id} className="flex items-start gap-2 break-all">
                <span className="mono-num shrink-0 text-text-tertiary">
                  {new Date(entry.at).toLocaleTimeString('zh-CN', { hour12: false })}
                </span>
                <span
                  className={cn(
                    'shrink-0 w-14 uppercase font-medium',
                    LEVEL_STYLES[entry.level],
                  )}
                >
                  {entry.level}
                </span>
                {entry.gpu ? (
                  <span className="shrink-0 text-text-tertiary">[{entry.gpu}]</span>
                ) : null}
                {entry.code ? (
                  <span className="shrink-0 text-status-warn">({entry.code})</span>
                ) : null}
                <span className="text-text-primary">{entry.message}</span>
              </div>
            ))}
            <div ref={bottomRef} />
          </div>
        )}
      </div>
    </div>
  )
}
