export type Vec3 = [number, number, number]
export type ParamValue = number | boolean
export type Severity = 'ok' | 'note' | 'warning' | 'error'

export interface ParamSpec {
  value: ParamValue
  min: number | null
  max: number | null
  step: number | null
  label: string
  unit: string
  whole: boolean
}

export interface Finding {
  check: string
  severity: Severity
  message: string
  at: Vec3 | null
}

export interface Report {
  size: Vec3
  volume_cm3: number
  filament_g: number
  min_wall: number | null
  needs_supports: boolean
  triangles: number
  findings: Finding[]
}

export interface Part {
  id: string
  design: string
  title: string
  request: string
  origin: 'template' | 'assistant' | 'ai'
  created: string
  specs: Record<string, ParamSpec>
  params: Record<string, ParamValue>
  report: Report
}

export interface Template {
  name: string
  title: string
  summary: string
}

export interface Component {
  name: string
  title: string
  size: Vec3
  source: string
  approximate: string
}

export interface Provider {
  name: string
  title: string
  needs_key: boolean
  default_model: string
  models: string[]
}

export interface Workshop {
  version: string
  sandbox: boolean
  printer: { name: string; bed: Vec3 }
  templates: Template[]
  components: Component[]
  providers: Provider[]
}

export type DesignStep =
  | { step: 'designing'; attempt: number; wrong?: string }
  | { step: 'building'; attempt: number }
  | { step: 'fixing'; attempt: number; problems: string[] }
  | { step: 'done'; attempt: number; part: Part }
  | { step: 'error'; error: string }
