export type Reply<T> = { ok: boolean; status: number; ms: number; body: T }

export async function call<T = unknown>(path: string, payload?: unknown): Promise<Reply<T>> {
  const started = performance.now()
  try {
    const res = await fetch(`/api${path}`, {
      method: payload === undefined ? "GET" : "POST",
      headers: { "Content-Type": "application/json" },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    })
    const text = await res.text()
    let body: unknown = text
    try {
      body = JSON.parse(text)
    } catch {
      // not JSON: show the raw text
    }
    return { ok: res.ok, status: res.status, ms: Math.round(performance.now() - started), body: body as T }
  } catch (error) {
    return { ok: false, status: 0, ms: Math.round(performance.now() - started), body: String(error) as T }
  }
}
