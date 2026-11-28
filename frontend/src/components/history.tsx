import { RiCheckLine } from "@remixicon/react"
import { useEffect, useRef } from "react"

import { preview, STREAM, when, type Message } from "@/practice"

/** The practice history, with how far this page has sent it. Picking a row only loads it into the editor. */
export function History({
  sent,
  onPick,
}: {
  sent: number
  onPick: (message: Message) => void
}) {
  const list = useRef<HTMLOListElement>(null)
  useEffect(() => {
    // keep the next message in view without scrolling the page
    const box = list.current
    const row = box?.children[Math.min(sent, STREAM.length - 1)] as
      HTMLElement | undefined
    if (box && row) box.scrollTop = row.offsetTop - box.clientHeight / 3
  }, [sent])
  return (
    <aside className="flex min-h-0 flex-col gap-2 lg:sticky lg:top-20 lg:max-h-[calc(100svh-6rem)]">
      <h2 className="font-heading text-base font-semibold">Practice history</h2>
      <p className="text-muted-foreground">
        <span className="tabular-nums">{sent}</span> of {STREAM.length} sent
        from this page. A restart of the service empties memory; use reset to
        bring this count back in step.
      </p>
      <ol
        ref={list}
        className="relative max-h-96 divide-y overflow-auto rounded-lg border lg:max-h-none"
      >
        {STREAM.map((message, index) => (
          <li key={message.id}>
            <button
              type="button"
              onClick={() => onPick(message)}
              aria-current={index === sent ? "step" : undefined}
              className="flex w-full cursor-pointer flex-col gap-0.5 px-3 py-2 text-left outline-none hover:bg-muted focus-visible:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset aria-[current=step]:bg-accent"
            >
              <span className="flex items-center gap-2 font-mono text-xs text-muted-foreground tabular-nums">
                {message.id}
                <span>{when(message.ts)}</span>
                <span className="ml-auto">
                  {message.type === "chat" ? "chat" : message.source}
                </span>
                {index < sent ? (
                  <RiCheckLine
                    aria-label="sent"
                    className="size-3.5 text-foreground"
                  />
                ) : (
                  <span className="size-3.5" aria-label="not sent" />
                )}
              </span>
              <span
                className={`line-clamp-2 ${index < sent ? "" : "text-muted-foreground"}`}
              >
                {preview(message)}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </aside>
  )
}
