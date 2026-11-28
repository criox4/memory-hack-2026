export type Reply<T = unknown> = {
  ok: boolean
  status: number
  ms: number
  body: T
}

export async function send<T = unknown>(
  url: string,
  payload?: unknown
): Promise<Reply<T>> {
  const started = performance.now()
  const done = (ok: boolean, status: number, body: unknown) => ({
    ok,
    status,
    ms: Math.round(performance.now() - started),
    body: body as T,
  })
  try {
    const res = await fetch(url, {
      method: payload === undefined ? "GET" : "POST",
      headers: { "Content-Type": "application/json" },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    })
    const text = await res.text()
    try {
      return done(res.ok, res.status, JSON.parse(text))
    } catch {
      return done(res.ok, res.status, text) // not JSON: show the raw text
    }
  } catch (error) {
    return done(false, 0, String(error))
  }
}

/** The memory service, through the dev server's proxy. */
export const call = <T = unknown>(path: string, payload?: unknown) =>
  send<T>(`/api${path}`, payload)
