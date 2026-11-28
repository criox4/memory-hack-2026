import { useEffect, useState } from "react"

import actionsRaw from "../../data/dev/persona_a/actions.jsonl?raw"
import questionsRaw from "../../data/dev/persona_a/questions.jsonl?raw"
import streamRaw from "../../data/dev/persona_a/stream.jsonl?raw"
import { call, type Reply } from "@/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"

type Message = { id: string; ts: string; type: string }
type Question = { id: string; after: string; question: string; reference_answer: string }
type Action = { id: string; after: string; request: string; expected_behavior: string }
type Answer = { answer?: string; evidence?: { message_id: string; text: string }[]; trace?: unknown }
type Acted = { reply?: string; trace?: unknown }

const lines = <T,>(raw: string): T[] =>
  raw.split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l) as T)
const STREAM = lines<Message>(streamRaw)
const QUESTIONS = lines<Question>(questionsRaw)
const ACTIONS = lines<Action>(actionsRaw)
const pretty = (value: unknown) => JSON.stringify(value, null, 2)

function Result({ reply }: { reply: Reply<unknown> | null }) {
  if (!reply) return null
  return (
    <div className="flex flex-col gap-2">
      <Badge variant={reply.ok ? "secondary" : "destructive"}>
        {reply.status || "no response"} · {reply.ms} ms
      </Badge>
      <pre className="max-h-96 overflow-auto rounded-md bg-muted p-3 font-mono text-xs break-words whitespace-pre-wrap">
        {typeof reply.body === "string" ? reply.body : pretty(reply.body)}
      </pre>
    </div>
  )
}

function Samples<T extends { id: string; after: string }>({
  items,
  label,
  onPick,
}: {
  items: T[]
  label: (item: T) => string
  onPick: (item: T) => void
}) {
  return (
    <details>
      <summary className="cursor-pointer text-muted-foreground">Practice examples ({items.length})</summary>
      <ul className="mt-2 flex max-h-56 flex-col gap-1 overflow-auto">
        {items.map((item) => (
          <li key={item.id}>
            <Button variant="ghost" className="h-auto w-full justify-start text-left whitespace-normal" onClick={() => onPick(item)}>
              <span className="font-mono text-xs text-muted-foreground">after {item.after}</span>
              {label(item)}
            </Button>
          </li>
        ))}
      </ul>
    </details>
  )
}

export function App() {
  const [healthy, setHealthy] = useState<boolean | null>(null)
  const [busy, setBusy] = useState("")
  const [armed, setArmed] = useState(false)

  const [next, setNext] = useState(0)
  const [draft, setDraft] = useState(() => pretty(STREAM[0]))
  const [until, setUntil] = useState(STREAM[STREAM.length - 1].id)
  const [sent, setSent] = useState<Reply<unknown> | null>(null)

  const [question, setQuestion] = useState("")
  const [expected, setExpected] = useState("")
  const [answered, setAnswered] = useState<Reply<Answer> | null>(null)

  const [request, setRequest] = useState("")
  const [behaviour, setBehaviour] = useState("")
  const [world, setWorld] = useState("http://host.docker.internal:8802")
  const [acted, setActed] = useState<Reply<Acted> | null>(null)

  const checkHealth = () => call("/health").then((r) => setHealthy(r.ok))
  useEffect(() => {
    call("/health").then((r) => setHealthy(r.ok))
  }, [])

  async function run(name: string, task: () => Promise<void>) {
    setBusy(name)
    try {
      await task()
    } finally {
      setBusy("")
    }
  }

  const show = (index: number) => {
    setNext(index)
    if (STREAM[index]) setDraft(pretty(STREAM[index]))
  }

  async function reset() {
    if (!armed) return setArmed(true)
    setArmed(false)
    await run("reset", async () => {
      const r = await call("/reset", {})
      setSent(r)
      setAnswered(null)
      setActed(null)
      if (r.ok) show(0)
    })
  }

  const sendDraft = () =>
    run("send", async () => {
      let message: Message
      try {
        message = JSON.parse(draft)
      } catch (error) {
        return setSent({ ok: false, status: 0, ms: 0, body: `Not valid JSON: ${error}` })
      }
      const r = await call("/message", { message })
      setSent(r)
      const index = STREAM.findIndex((m) => m.id === message.id)
      if (r.ok && index >= 0) show(index + 1)
    })

  const replay = () =>
    run("replay", async () => {
      const end = STREAM.findIndex((m) => m.id === until.trim())
      if (end < next) {
        return setSent({ ok: false, status: 0, ms: 0, body: `Pick a practice message id from ${STREAM[next]?.id ?? "(none left)"} onwards.` })
      }
      for (let i = next; i <= end; i++) {
        const r = await call("/message", { message: STREAM[i] })
        setSent({ ...r, body: { sent: STREAM[i].id, response: r.body } })
        if (!r.ok) return
        show(i + 1)
      }
    })

  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-4 p-4 text-sm">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-medium">Memory service tester</h1>
        <div className="flex items-center gap-2">
          <Badge variant={healthy ? "secondary" : "destructive"}>
            {healthy === null ? "checking" : healthy ? "service up" : "service down"}
          </Badge>
          <Button variant="outline" onClick={checkHealth}>GET /health</Button>
          <Button variant="destructive" disabled={!!busy} onClick={reset} onBlur={() => setArmed(false)}>
            {armed ? "Click again to wipe memory" : "POST /reset"}
          </Button>
        </div>
      </header>

      <Tabs defaultValue="message">
        <TabsList>
          <TabsTrigger value="message">/message</TabsTrigger>
          <TabsTrigger value="answer">/answer</TabsTrigger>
          <TabsTrigger value="act">/act</TabsTrigger>
        </TabsList>

        <TabsContent value="message">
          <Card>
            <CardHeader>
              <CardTitle>Send history</CardTitle>
              <CardDescription>
                Messages arrive one at a time, in time order. {next} of {STREAM.length} practice messages sent from this page.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              <label htmlFor="draft">Message JSON (editable)</label>
              <Textarea id="draft" className="h-56 font-mono text-xs" value={draft} onChange={(e) => setDraft(e.target.value)} />
              <div className="flex flex-wrap items-center gap-2">
                <Button disabled={!!busy} onClick={sendDraft}>{busy === "send" ? "Sending…" : "Send this message"}</Button>
                <label htmlFor="until" className="ml-auto">Replay practice up to</label>
                <Input id="until" className="w-20" value={until} onChange={(e) => setUntil(e.target.value)} />
                <Button variant="outline" disabled={!!busy} onClick={replay}>{busy === "replay" ? "Replaying…" : "Replay"}</Button>
              </div>
              <Result reply={sent} />
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="answer">
          <Card>
            <CardHeader>
              <CardTitle>Ask a question</CardTitle>
              <CardDescription>“Now” is the time of the latest message sent.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              <form
                className="flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault()
                  run("answer", async () => setAnswered(await call<Answer>("/answer", { question })))
                }}
              >
                <Input aria-label="Question" placeholder="When is my dentist appointment?" value={question}
                  onChange={(e) => { setQuestion(e.target.value); setExpected("") }} />
                <Button type="submit" disabled={!!busy || !question.trim()}>{busy === "answer" ? "Asking…" : "Ask"}</Button>
              </form>
              <Samples items={QUESTIONS} label={(q) => q.question}
                onPick={(q) => { setQuestion(q.question); setExpected(`After ${q.after}: ${q.reference_answer}`) }} />
              {expected && <p className="text-muted-foreground">Reference. {expected}</p>}
              {answered?.ok && (
                <div className="flex flex-col gap-2">
                  <p className="text-base">{answered.body.answer}</p>
                  <ul className="flex flex-col gap-1">
                    {answered.body.evidence?.map((e, i) => (
                      <li key={i} className="rounded-md border p-2">
                        <span className="font-mono text-xs text-muted-foreground">{e.message_id}</span> {e.text}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <Result reply={answered} />
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="act">
          <Card>
            <CardHeader>
              <CardTitle>Run a job</CardTitle>
              <CardDescription>
                Needs the mock world: python3 -m world.server --port 8802 --persona data/dev/persona_a --date 2026-11-10
                (use the date of the latest message). This changes that world.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              <label htmlFor="world">Mock world URL, as the service reaches it</label>
              <Input id="world" value={world} onChange={(e) => setWorld(e.target.value)} />
              <label htmlFor="request">Request</label>
              <Textarea id="request" placeholder="Remind me on Thursday morning to buy Priya's gift." value={request}
                onChange={(e) => { setRequest(e.target.value); setBehaviour("") }} />
              <Button className="self-start" disabled={!!busy || !request.trim()}
                onClick={() => run("act", async () => {
                  const base = world.replace(/\/+$/, "")
                  setActed(await call<Acted>("/act", { request, mcp_url: `${base}/mcp`, tools_url: `${base}/tools` }))
                })}>
                {busy === "act" ? "Working… (up to 90 s)" : "Run"}
              </Button>
              <Samples items={ACTIONS} label={(a) => a.request}
                onPick={(a) => { setRequest(a.request); setBehaviour(`After ${a.after}: ${a.expected_behavior}`) }} />
              {behaviour && <p className="text-muted-foreground">Expected. {behaviour}</p>}
              {acted?.ok && <p className="text-base whitespace-pre-wrap">{acted.body.reply}</p>}
              <Result reply={acted} />
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </main>
  )
}

export default App
