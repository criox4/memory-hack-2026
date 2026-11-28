import actionsRaw from "../../data/dev/persona_a/actions.jsonl?raw"
import questionsRaw from "../../data/dev/persona_a/questions.jsonl?raw"
import streamRaw from "../../data/dev/persona_a/stream.jsonl?raw"

export type Message = {
  id: string
  ts: string
  type: "chat" | "event"
  turns?: { role: string; content: string }[]
  source?: string
  op?: string
  data?: Record<string, unknown>
}
export type Question = {
  id: string
  after: string
  question: string
  reference_answer: string
}
export type Job = {
  id: string
  after: string
  request: string
  expected_behavior: string
}

const lines = <T>(raw: string): T[] =>
  raw
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as T)

export const STREAM = lines<Message>(streamRaw)
export const QUESTIONS = lines<Question>(questionsRaw)
export const JOBS = lines<Job>(actionsRaw)

/** How many messages must have been sent for "now" to be the message `id`. */
export const countThrough = (id: string) =>
  STREAM.findIndex((m) => m.id === id) + 1

export function preview(message: Message): string {
  if (message.type === "chat")
    return message.turns?.find((t) => t.role === "user")?.content ?? ""
  const d = message.data ?? {}
  return String(d.text ?? d.subject ?? d.title ?? d.id ?? message.op ?? "")
}

export const when = (ts: string) =>
  new Date(ts).toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
