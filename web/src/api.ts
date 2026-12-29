import type {
  DesignStep,
  ParamValue,
  Manual,
  Part,
  ProjectDetail,
  ProjectLine,
  ProjectScene,
  Review,
  ShoppingList,
  Wiring,
  Workshop,
} from './types.ts'

export class ApiError extends Error {}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await send(path, init)
  return (response.status === 204 ? undefined : await response.json()) as T
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = await fetch(`/api/${path}`, init)
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError('The workshop is not answering. Is it still running?')
  }
  if (!response.ok) throw new ApiError(await reason(response))
  return response
}

async function reason(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { error?: unknown }
    if (typeof body.error === 'string') return sentence(body.error)
  } catch {
    // Una respuesta sin JSON no trae explicación: se cuenta con el código.
  }
  return `The workshop refused that (${response.status}).`
}

/** Los mensajes del taller vienen en minúscula, para encajar dentro de otras frases. */
export function sentence(text: string): string {
  const trimmed = text.trim()
  const start = trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
  return /[.!?…]$/.test(start) ? start : `${start}.`
}

function post(body: unknown, extra?: RequestInit): RequestInit {
  return {
    method: 'POST',
    body: JSON.stringify(body),
    ...extra,
    headers: { 'Content-Type': 'application/json', ...extra?.headers },
  }
}

export const getWorkshop = () => request<Workshop>('workshop')
export const getParts = () => request<Part[]>('parts')
export const getPart = (id: string) => request<Part>(`parts/${encodeURIComponent(id)}`)
export const fromTemplate = (template: string) => request<Part>('parts', post({ template }))
export const deletePart = (id: string) => request<void>(`parts/${id}`, { method: 'DELETE' })
export const adjustPart = (id: string, params: Record<string, ParamValue>, signal: AbortSignal) =>
  request<Part>(`parts/${id}/adjust`, post({ params }, { signal }))
export const fileUrl = (id: string, kind: 'stl' | 'png' | 'step' | 'py') => `/api/parts/${id}/${kind}`

const versioned = (path: string, version: number) => `${path}?version=${version}`

export const getProjects = () => request<ProjectLine[]>('projects')
export const getProject = (id: string, version: number | null, signal: AbortSignal) =>
  request<ProjectDetail>(version === null ? `projects/${id}` : versioned(`projects/${id}`, version), { signal })
export const getReview = (id: string, version: number, signal: AbortSignal) =>
  request<Review>(versioned(`projects/${id}/review`, version), { signal })
export const getScene = (id: string, version: number, signal: AbortSignal) =>
  request<ProjectScene>(versioned(`projects/${id}/scene`, version), { signal })
export const getWiring = (id: string, version: number, signal: AbortSignal) =>
  request<Wiring>(versioned(`projects/${id}/wiring`, version), { signal })
export const getShopping = (id: string, version: number, signal: AbortSignal) =>
  request<ShoppingList>(versioned(`projects/${id}/shopping`, version), { signal })
export const getManual = (id: string, version: number, signal: AbortSignal) =>
  request<Manual>(versioned(`projects/${id}/manual`, version), { signal })
export const stepUrl = (id: string, version: number, step: string) =>
  `/api/${versioned(`projects/${id}/steps/${encodeURIComponent(step)}`, version)}`
export const programUrl = (id: string, name: string, version: number) =>
  `/api/${versioned(`projects/${id}/firmware/${encodeURIComponent(name)}`, version)}`
export const wiringUrl = (id: string, version: number) => `/api/${versioned(`projects/${id}/svg`, version)}`
export const restoreProject = (id: string, version: number) =>
  request<ProjectDetail>(`projects/${id}/restore`, post({ version }))
export const deleteProject = (id: string) => request<void>(`projects/${id}`, { method: 'DELETE' })
export const drawingUrl = (id: string, version: number) => `/api/${versioned(`projects/${id}/png`, version)}`

export interface DesignRequest {
  request: string
  provider: string
  model: string
  must_fit: string[]
  previous: string | null
}

/** El diseño, paso a paso, mientras ocurre. */
export async function* designPart(
  body: DesignRequest,
  key: string,
  signal: AbortSignal,
): AsyncGenerator<DesignStep> {
  const headers: Record<string, string> = key ? { 'X-Provider-Key': key } : {}
  const response = await send('design', post(body, { signal, headers }))
  if (!response.body) throw new ApiError('The workshop answered nothing.')
  let finished = false
  for await (const line of readLines(response.body)) {
    const step = JSON.parse(line) as DesignStep
    finished = step.step === 'done' || step.step === 'error'
    yield step
  }
  if (!finished) throw new ApiError('The workshop stopped halfway. Try again.')
}

export async function* readLines(stream: ReadableStream<Uint8Array>): AsyncGenerator<string> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let rest = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      rest += done ? decoder.decode() : decoder.decode(value, { stream: true })
      const lines = rest.split('\n')
      rest = lines.pop() ?? ''
      for (const line of lines) if (line.trim()) yield line
      if (done) break
    }
    if (rest.trim()) yield rest
  } finally {
    await reader.cancel()
  }
}
