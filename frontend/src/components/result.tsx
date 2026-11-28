import { RiCheckLine, RiCloseLine } from "@remixicon/react"
import { useState } from "react"

import type { Reply } from "@/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

const pretty = (value: unknown) =>
  typeof value === "string" ? value : JSON.stringify(value, null, 2)

type Step = Record<string, unknown>

function Trace({ steps }: { steps: Step[] }) {
  return (
    <details>
      <summary className="cursor-pointer font-medium">
        Trace · {steps.length} steps
      </summary>
      <ol className="mt-2 divide-y rounded-lg border">
        {steps.map((step, index) => {
          const name = String(step.tool ?? step.step ?? "step")
          const failed = step.ok === false
          const rest = Object.fromEntries(
            Object.entries(step).filter(
              ([key]) => !["tool", "step", "ok"].includes(key)
            )
          )
          return (
            <li key={index}>
              <details>
                <summary className="flex cursor-pointer items-center gap-2 px-3 py-2">
                  {"ok" in step &&
                    (failed ? (
                      <RiCloseLine
                        aria-label="failed"
                        className="size-4 shrink-0 text-destructive"
                      />
                    ) : (
                      <RiCheckLine
                        aria-label="succeeded"
                        className="size-4 shrink-0"
                      />
                    ))}
                  <span className="font-mono text-xs">{name}</span>
                  <span className="truncate text-xs text-muted-foreground">
                    {JSON.stringify(step.args ?? rest)}
                  </span>
                </summary>
                <pre className="max-h-64 overflow-auto bg-muted px-3 py-2 font-mono text-xs break-words whitespace-pre-wrap">
                  {pretty(rest)}
                </pre>
              </details>
            </li>
          )
        })}
      </ol>
    </details>
  )
}

/** Status line, trace and raw body of one call. */
export function Result({ reply }: { reply: Reply | null }) {
  const [copied, setCopied] = useState(false)
  if (!reply) return null
  const trace = (reply.body as { trace?: Step[] } | null)?.trace
  const raw = pretty(reply.body)
  return (
    <div className="flex flex-col gap-3" aria-live="polite">
      <div className="flex items-center gap-2">
        <Badge
          variant={reply.ok ? "secondary" : "destructive"}
          className="tabular-nums"
        >
          {reply.status || "no response"} · {reply.ms.toLocaleString()} ms
        </Badge>
        <Button
          variant="ghost"
          size="sm"
          className="ml-auto"
          onClick={() =>
            navigator.clipboard.writeText(raw).then(() => {
              setCopied(true)
              setTimeout(() => setCopied(false), 1500)
            })
          }
        >
          {copied ? "Copied" : "Copy response"}
        </Button>
      </div>
      {!!trace?.length && <Trace steps={trace} />}
      <details open={!reply.ok}>
        <summary className="cursor-pointer font-medium">Raw response</summary>
        <pre className="mt-2 max-h-80 overflow-auto rounded-lg bg-muted p-3 font-mono text-xs break-words whitespace-pre-wrap">
          {raw}
        </pre>
      </details>
    </div>
  )
}
