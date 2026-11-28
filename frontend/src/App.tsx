import { RiMoonLine, RiSunLine } from "@remixicon/react"
import { useEffect, useRef, useState, type KeyboardEvent } from "react"

import { call, send, type Reply } from "@/api"
import { History } from "@/components/history"
import { Result } from "@/components/result"
import { useTheme } from "@/components/theme-provider"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import {
  countThrough,
  JOBS,
  QUESTIONS,
  STREAM,
  when,
  type Job,
  type Message,
} from "@/practice"

type Answer = {
  answer?: string
  evidence?: { message_id: string; text: string }[]
}
type Acted = { reply?: string }

const pretty = (value: unknown) => JSON.stringify(value, null, 2)
const WORLDS = {
  Docker: "http://host.docker.internal:8802",
  "Docker world": "http://world:8802",
  "This machine": "http://localhost:8802",
}
const SELECT =
  "h-8 min-w-0 cursor-pointer rounded-lg border border-input bg-background px-2 outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"

function stored(key: string, fallback: string) {
  try {
    return localStorage.getItem(key) ?? fallback
  } catch {
    return fallback
  }
}
function store(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // private window: the setting just is not remembered
  }
}

/** ⌘/Ctrl + Enter inside a text area. */
function isSubmit(event: KeyboardEvent) {
  const yes = event.key === "Enter" && (event.metaKey || event.ctrlKey)
  if (yes) event.preventDefault()
  return yes
}

export function App() {
  const { theme, setTheme } = useTheme()
  const dark =
    theme === "dark" ||
    (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches)

  const [healthy, setHealthy] = useState<boolean | null>(null)
  const [busy, setBusy] = useState("")
  const [armed, setArmed] = useState(false)
  const [tab, setTab] = useState("message")

  const [sent, setSent] = useState(() =>
    Math.min(Number(stored("sent", "0")) || 0, STREAM.length)
  )
  const sentRef = useRef(sent)
  const stop = useRef(false)

  const [draft, setDraft] = useState(() =>
    pretty(STREAM[Math.min(sent, STREAM.length - 1)])
  )
  const [until, setUntil] = useState(STREAM[STREAM.length - 1].id)
  const [chat, setChat] = useState("")
  const [messaged, setMessaged] = useState<Reply | null>(null)

  const [question, setQuestion] = useState("")
  const [questionId, setQuestionId] = useState("")
  const [answered, setAnswered] = useState<Reply<Answer> | null>(null)

  const [request, setRequest] = useState("")
  const [jobId, setJobId] = useState("")
  const [world, setWorld] = useState(() => stored("world", WORLDS.Docker))
  const [rewind, setRewind] = useState(() => stored("rewind", "yes") === "yes")
  const [keep, setKeep] = useState(() => stored("keep", "no") === "yes")
  const [acted, setActed] = useState<Reply<Acted> | null>(null)
  const [ran, setRan] = useState<{ job: Job; reply: Reply<Acted> }[]>([])

  const now = sent ? STREAM[sent - 1] : null
  const example = QUESTIONS.find((q) => q.id === questionId)
  const job = JOBS.find((j) => j.id === jobId)

  const checkHealth = () => call("/health").then((r) => setHealthy(r.ok))
  useEffect(() => {
    const ping = () => call("/health").then((r) => setHealthy(r.ok))
    ping()
    const timer = setInterval(ping, 10_000)
    return () => clearInterval(timer)
  }, [])

  async function run(name: string, task: () => Promise<void>) {
    setBusy(name)
    stop.current = false
    try {
      await task()
    } finally {
      setBusy("")
    }
  }

  function moveTo(count: number) {
    sentRef.current = count
    setSent(count)
    store("sent", String(count))
    if (STREAM[count]) setDraft(pretty(STREAM[count]))
  }

  async function wipe() {
    const r = await call("/reset", {})
    setMessaged(r)
    setAnswered(null)
    setActed(null)
    setRan([])
    if (r.ok) moveTo(0)
    return r.ok
  }

  async function replayTo(count: number) {
    while (sentRef.current < count) {
      if (stop.current) return false
      const message = STREAM[sentRef.current]
      const r = await call("/message", { message })
      setMessaged({ ...r, body: { sent: message.id, response: r.body } })
      if (!r.ok) return false
      moveTo(sentRef.current + 1)
    }
    return true
  }

  /**
   * Bring memory to the moment an example was written for. With "keep loaded
   * memory", never reset: what is already there stays, only missing messages go.
   */
  async function prepare(after: string) {
    const target = countThrough(after)
    if (!keep && sentRef.current > target && !(await wipe())) return false
    return replayTo(target)
  }

  const sendDraft = () =>
    run("send", async () => {
      let message: Message
      try {
        message = JSON.parse(draft)
      } catch (error) {
        return setMessaged({
          ok: false,
          status: 0,
          ms: 0,
          body: `This is not valid JSON: ${error}`,
        })
      }
      const r = await call("/message", { message })
      setMessaged(r)
      if (r.ok && message.id === STREAM[sentRef.current]?.id)
        moveTo(sentRef.current + 1)
    })

  const sendChat = () => {
    if (busy || !chat.trim()) return
    run("chat", async () => {
      const base = now ? new Date(now.ts).getTime() + 60_000 : Date.now()
      const ts =
        new Date(base + 5.5 * 3_600_000).toISOString().slice(0, 19) + "+05:30"
      const message = {
        id: `c${Date.now()}`,
        ts,
        type: "chat",
        turns: [{ role: "user", content: chat }],
      }
      const r = await call("/message", { message })
      setMessaged({ ...r, body: { sent: message, response: r.body } })
      if (r.ok) setChat("")
    })
  }

  const ask = () => {
    if (busy || !question.trim()) return
    run("answer", async () => {
      setAnswered(null)
      if (example && !(await prepare(example.after))) return
      setAnswered(await call<Answer>("/answer", { question }))
    })
  }

  /** One /act call. For a practice job, memory is prepared and the world set to match it. */
  async function runJob(text: string, job?: Job): Promise<Reply<Acted> | null> {
    if (job) {
      if (!(await prepare(job.after))) return null
      if (rewind) {
        const { ts } = STREAM[sentRef.current - 1] // where memory is now
        const r = await send("/world/admin/load", {
          persona_dir: "data/dev/persona_a",
          date: ts.slice(0, 10),
          clock: ts,
          until: ts,
        })
        if (!r.ok) {
          return {
            ...r,
            body: {
              reply:
                "The mock world could not be rewound, so the job did not run.",
              ...(r.body as object),
            },
          }
        }
      }
    }
    const base = world.replace(/\/+$/, "")
    return call<Acted>("/act", {
      request: text,
      mcp_url: `${base}/mcp`,
      tools_url: `${base}/tools`,
    })
  }

  const act = () => {
    if (busy || !request.trim()) return
    run("act", async () => {
      setActed(null)
      setActed(await runJob(request, job))
    })
  }

  const actAll = () =>
    run("all", async () => {
      setRan([])
      if (!keep && !(await wipe())) return
      for (const job of JOBS) {
        if (stop.current) return
        const reply = await runJob(job.request, job)
        if (!reply) return
        setRan((done) => [...done, { job, reply }])
      }
    })

  const setup = (after: string, verb: string) => {
    const target = countThrough(after)
    if (sent === target || (keep && sent > target)) return verb
    return sent < target
      ? `Replay to ${after}, then ${verb.toLowerCase()}`
      : `Reset, replay to ${after}, then ${verb.toLowerCase()}`
  }

  const replaying =
    busy === "all" ||
    (["replay", "answer", "act"].includes(busy) && sent < STREAM.length)

  return (
    <div className="min-h-svh text-sm">
      <header className="sticky top-0 z-10 border-b bg-background">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
          <h1 className="font-heading text-lg font-semibold tracking-tight">
            Memory service tester
          </h1>
          <button
            type="button"
            onClick={checkHealth}
            title="Check /health now"
            className="flex cursor-pointer items-center gap-2 rounded-md outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            <span
              className={`size-2 rounded-full ${healthy ? "bg-primary" : healthy === false ? "bg-destructive" : "bg-muted-foreground"}`}
            />
            {healthy === null
              ? "Checking"
              : healthy
                ? "Service up"
                : "Service down"}
          </button>
          <p className="text-muted-foreground tabular-nums">
            {now
              ? `Now: ${when(now.ts)} IST, after ${now.id}`
              : "Memory: nothing sent from this page"}
          </p>
          <div className="ml-auto flex items-center gap-3">
            <label
              className="flex cursor-pointer items-center gap-2"
              title="Ask and Act use what is already in memory: no reset, no reload"
            >
              <input
                type="checkbox"
                className="size-4 accent-primary"
                checked={keep}
                disabled={!!busy}
                onChange={(e) => {
                  setKeep(e.target.checked)
                  store("keep", e.target.checked ? "yes" : "no")
                }}
              />
              Keep loaded memory
            </label>
            <Button
              variant="outline"
              size="icon"
              aria-label={dark ? "Use light theme" : "Use dark theme"}
              onClick={() => setTheme(dark ? "light" : "dark")}
            >
              {dark ? <RiSunLine /> : <RiMoonLine />}
            </Button>
            <Button
              variant="destructive"
              disabled={!!busy}
              onBlur={() => setArmed(false)}
              onClick={() => {
                if (!armed) return setArmed(true)
                setArmed(false)
                run("reset", async () => void (await wipe()))
              }}
            >
              {armed ? "Click again to wipe memory" : "Reset memory"}
            </Button>
          </div>
        </div>
        {healthy === false && (
          <p
            role="alert"
            className="border-t bg-destructive/10 px-4 py-2 text-center text-destructive"
          >
            No answer from the service. Start it with: docker compose -f
            docker-compose.yml -f compose.extra.yml up -d
          </p>
        )}
      </header>

      <main className="mx-auto grid max-w-6xl gap-8 px-4 py-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <Tabs
          value={tab}
          onValueChange={(value) => setTab(String(value))}
          className="min-w-0 gap-5"
        >
          <div className="flex flex-wrap items-center gap-3">
            <TabsList>
              <TabsTrigger value="message" className="px-3">
                Send
              </TabsTrigger>
              <TabsTrigger value="answer" className="px-3">
                Ask
              </TabsTrigger>
              <TabsTrigger value="act" className="px-3">
                Act
              </TabsTrigger>
            </TabsList>
            <code className="font-mono text-xs text-muted-foreground">
              POST /{tab}
            </code>
            {replaying && (
              <Button
                variant="outline"
                size="sm"
                className="ml-auto"
                onClick={() => (stop.current = true)}
              >
                {busy === "all" ? "Stop" : "Stop after this message"}
              </Button>
            )}
          </div>
          {replaying && (
            <progress
              className="h-1 w-full"
              value={sent}
              max={STREAM.length}
              aria-label="Practice messages sent"
            />
          )}

          <TabsContent value="message" className="flex flex-col gap-6">
            <section className="flex flex-col gap-3">
              <h2 className="font-heading text-base font-semibold">
                Replay the practice history
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <label htmlFor="until">Up to</label>
                <select
                  id="until"
                  className={`${SELECT} font-mono`}
                  value={until}
                  onChange={(e) => setUntil(e.target.value)}
                >
                  {STREAM.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.id}
                    </option>
                  ))}
                </select>
                <Button
                  disabled={!!busy || countThrough(until) <= sent}
                  onClick={() =>
                    run(
                      "replay",
                      async () => void (await replayTo(countThrough(until)))
                    )
                  }
                >
                  {busy === "replay" ? "Replaying…" : "Replay"}
                </Button>
                <span className="text-muted-foreground">
                  {countThrough(until) <= sent
                    ? "Already sent. Reset to replay again."
                    : `${countThrough(until) - sent} messages, with live model calls`}
                </span>
              </div>
            </section>
            <section className="flex flex-col gap-3">
              <h2 className="font-heading text-base font-semibold">
                Say something new
              </h2>
              <Textarea
                aria-label="Chat message"
                placeholder="My locker number is 311 now."
                value={chat}
                onChange={(e) => setChat(e.target.value)}
                onKeyDown={(e) => {
                  if (isSubmit(e)) sendChat()
                }}
              />
              <div className="flex items-center gap-3">
                <Button disabled={!!busy || !chat.trim()} onClick={sendChat}>
                  {busy === "chat" ? "Sending…" : "Send chat"}
                </Button>
                <span className="text-muted-foreground">
                  Stamped one minute after “now”. ⌘/Ctrl + Enter sends.
                </span>
              </div>
            </section>
            <details>
              <summary className="cursor-pointer font-heading text-base font-semibold">
                Edit raw message JSON
              </summary>
              <div className="mt-3 flex flex-col items-start gap-3">
                <Textarea
                  aria-label="Message JSON"
                  spellCheck={false}
                  className="h-64 font-mono text-xs"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (isSubmit(e)) sendDraft()
                  }}
                />
                <Button variant="outline" disabled={!!busy} onClick={sendDraft}>
                  {busy === "send" ? "Sending…" : "Send this JSON"}
                </Button>
              </div>
            </details>
            <Result reply={messaged} />
          </TabsContent>

          <TabsContent value="answer" className="flex flex-col gap-4">
            <label className="flex flex-col gap-1.5">
              Practice question
              <select
                className={`${SELECT} w-full`}
                value={questionId}
                onChange={(e) => {
                  setQuestionId(e.target.value)
                  setQuestion(
                    QUESTIONS.find((q) => q.id === e.target.value)?.question ??
                      ""
                  )
                  setAnswered(null)
                }}
              >
                <option value="">None: ask about what is in memory now</option>
                {QUESTIONS.map((q) => (
                  <option key={q.id} value={q.id}>
                    after {q.after} · {q.question}
                  </option>
                ))}
              </select>
            </label>
            <form
              className="flex gap-2"
              onSubmit={(e) => {
                e.preventDefault()
                ask()
              }}
            >
              <Input
                aria-label="Question"
                placeholder="When is my dentist appointment?"
                value={question}
                onChange={(e) => {
                  setQuestion(e.target.value)
                  setQuestionId("")
                }}
              />
              <Button type="submit" disabled={!!busy || !question.trim()}>
                {busy === "answer"
                  ? "Working…"
                  : example
                    ? setup(example.after, "Ask")
                    : "Ask"}
              </Button>
            </form>
            {(answered || example) && (
              <div className="grid gap-4 sm:grid-cols-2">
                <section className="flex flex-col gap-1">
                  <h2 className="font-medium">Answer</h2>
                  <p className="text-base text-pretty">
                    {answered?.ok ? (
                      answered.body.answer
                    ) : (
                      <span className="text-muted-foreground">
                        Not asked yet.
                      </span>
                    )}
                  </p>
                </section>
                {example && (
                  <section className="flex flex-col gap-1">
                    <h2 className="font-medium">Reference answer</h2>
                    <p className="text-base text-pretty text-muted-foreground">
                      {example.reference_answer}
                    </p>
                  </section>
                )}
              </div>
            )}
            {answered?.ok && (
              <section className="flex flex-col gap-2">
                <h2 className="font-medium">Evidence</h2>
                {answered.body.evidence?.length ? (
                  <ul className="divide-y rounded-lg border">
                    {answered.body.evidence.map((e, i) => (
                      <li key={i} className="flex gap-3 px-3 py-2">
                        <span className="font-mono text-xs text-muted-foreground">
                          {e.message_id}
                        </span>
                        <span className="min-w-0 break-words">{e.text}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-muted-foreground">
                    The service returned no evidence.
                  </p>
                )}
              </section>
            )}
            <Result reply={answered} />
          </TabsContent>

          <TabsContent value="act" className="flex flex-col gap-4">
            <label className="flex flex-col gap-1.5">
              Practice job
              <select
                className={`${SELECT} w-full`}
                value={jobId}
                onChange={(e) => {
                  setJobId(e.target.value)
                  setRequest(
                    JOBS.find((j) => j.id === e.target.value)?.request ?? ""
                  )
                  setActed(null)
                }}
              >
                <option value="">None: run my own request</option>
                {JOBS.map((j) => (
                  <option key={j.id} value={j.id}>
                    after {j.after} · {j.request}
                  </option>
                ))}
              </select>
            </label>
            <Textarea
              aria-label="Request"
              placeholder="Remind me on Thursday morning to buy Priya's gift."
              value={request}
              onChange={(e) => {
                setRequest(e.target.value)
                setJobId("")
              }}
              onKeyDown={(e) => {
                if (isSubmit(e)) act()
              }}
            />
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-1.5 font-medium">
                Mock world, as the service reaches it
              </legend>
              <div className="flex flex-wrap gap-2">
                {Object.entries(WORLDS).map(([label, url]) => (
                  <Button
                    key={label}
                    variant={world === url ? "secondary" : "outline"}
                    size="sm"
                    aria-pressed={world === url}
                    onClick={() => {
                      setWorld(url)
                      store("world", url)
                    }}
                  >
                    {label}
                  </Button>
                ))}
                <Input
                  aria-label="Mock world URL"
                  className="min-w-48 flex-1 font-mono text-xs"
                  value={world}
                  onChange={(e) => {
                    setWorld(e.target.value)
                    store("world", e.target.value)
                  }}
                />
              </div>
              <label className="flex cursor-pointer items-center gap-2">
                <input
                  type="checkbox"
                  className="size-4 accent-primary"
                  checked={rewind}
                  onChange={(e) => {
                    setRewind(e.target.checked)
                    store("rewind", e.target.checked ? "yes" : "no")
                  }}
                />
                For practice jobs, set the world to memory’s moment first
                (discards earlier changes)
              </label>
            </fieldset>
            <div className="flex flex-wrap items-center gap-2">
              <Button disabled={!!busy || !request.trim()} onClick={act}>
                {busy === "act"
                  ? "Working… (up to 90 s)"
                  : job
                    ? setup(job.after, "Run")
                    : "Run"}
              </Button>
              <Button variant="outline" disabled={!!busy} onClick={actAll}>
                {busy === "all"
                  ? `Running… ${ran.length} of ${JOBS.length} done`
                  : keep
                    ? `Run all ${JOBS.length} jobs`
                    : `Reset memory and run all ${JOBS.length} jobs`}
              </Button>
            </div>
            {(acted || job) && (
              <div className="grid gap-4 sm:grid-cols-2">
                <section className="flex flex-col gap-1">
                  <h2 className="font-medium">Reply</h2>
                  <p className="whitespace-pre-wrap">
                    {acted?.body?.reply ?? (
                      <span className="text-muted-foreground">
                        Not run yet.
                      </span>
                    )}
                  </p>
                </section>
                {job && (
                  <section className="flex flex-col gap-1">
                    <h2 className="font-medium">Expected behaviour</h2>
                    <p className="text-muted-foreground">
                      {job.expected_behavior}
                    </p>
                  </section>
                )}
              </div>
            )}
            <Result reply={acted} />
            {ran.length > 0 && (
              <section className="flex flex-col gap-2">
                <h2 className="font-medium">
                  All jobs: {ran.length} of {JOBS.length} run
                </h2>
                <ul className="divide-y rounded-lg border">
                  {ran.map(({ job, reply }) => (
                    <li key={job.id} className="flex flex-col gap-1 px-3 py-2">
                      <p className="font-medium">
                        <span className="font-mono text-xs text-muted-foreground">
                          {job.id}
                        </span>{" "}
                        {job.request}
                      </p>
                      <p
                        className={`break-words whitespace-pre-wrap ${reply.ok ? "" : "text-destructive"}`}
                      >
                        {reply.body?.reply ??
                          `HTTP ${reply.status}: ${pretty(reply.body)}`}
                      </p>
                      <p className="text-muted-foreground">
                        Expected: {job.expected_behavior}
                      </p>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </TabsContent>
        </Tabs>

        <History
          sent={sent}
          onPick={(message) => {
            setDraft(pretty(message))
            setTab("message")
          }}
        />
      </main>
    </div>
  )
}

export default App
