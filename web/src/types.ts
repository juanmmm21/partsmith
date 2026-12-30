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

export type ComponentKind =
  | 'board' | 'servo' | 'motor' | 'camera' | 'sensor' | 'display' | 'driver' | 'supply' | 'other'

export interface Component {
  name: string
  title: string
  kind: ComponentKind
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

// --- proyectos -----------------------------------------------------------------------------------

export type ProjectStage =
  | 'coherence'
  | 'assembly'
  | 'loads'
  | 'stability'
  | 'wiring'
  | 'power'
  | 'firmware'
  | 'shopping'
  | 'build'

/** Grados de cada articulación. */
export type Angles = Record<string, number>

export interface ProjectLine {
  id: string
  version: number
  title: string
  request: string
  updated: string
  drawable: boolean
}

export interface Changes {
  added: string[]
  removed: string[]
  changed: string[]
}

export interface VersionLine {
  version: number
  created: string
  note: string
}

export interface ProjectDetail extends ProjectLine {
  note: string
  /** Hay un esquema de cables que enseñar. */
  wired: boolean
  /** Se puede contar lo que hay que comprar. */
  listed: boolean
  /** Hay pasos de montaje que enseñar. */
  stepped: boolean
  /** Los ficheros que hay que llevar a la placa; vacío si no hay programa. */
  programmed: string[]
  changes: Changes | null
  versions: VersionLine[]
}

export interface Issue {
  stage: ProjectStage
  severity: Severity
  message: string
  about: string[]
  angles: Angles
}

export interface Review {
  ok: boolean
  issues: Issue[]
  checked: ProjectStage[]
  not_checked: ProjectStage[]
  reach_mm: number | null
  motors: MotorLoad[]
  standing: Standing[]
}

/** Cómo se tiene en pie algo que se apoya sin sujetar, en su peor postura. */
export interface Standing {
  rests_on: string[]
  weight_g: number
  /** Lo que se puede inclinar antes de volcar; nulo si son más de 60°. */
  tilt_deg: number | null
  outside_mm: number
  loaded: boolean
  angles: Angles
}

/** Lo que el peso le pide a un motor en su peor postura, en N·m. */
export interface MotorLoad {
  joint: string
  motor: string
  hanging_g: number
  torque: number
  /** Lo que puede sostener; `rated` dice si viene de su hoja o es un tercio del par de bloqueo. */
  holds: number | null
  rated: boolean
  stall: number | null
  angles: Angles
}

export type Solid =
  | { kind: 'box'; at: Vec3; size: Vec3 }
  | { kind: 'cylinder'; at: Vec3; diameter: number; height: number }

export interface SceneElement {
  name: string
  kind: 'part' | 'space' | 'unit'
  title: string
  purpose: string
  component: string | null
  part: string | null
  /** Matriz 4 × 4 por filas. */
  pose: number[]
  solids: Solid[]
}

export interface SceneBody {
  id: string
  elements: SceneElement[]
}

export interface Hinge {
  id: string
  parent: string
  child: string
  turns: boolean
  at: Vec3
  axis: Vec3
  low: number
  high: number
  start: number
}

export interface ProjectScene {
  bodies: SceneBody[]
  joints: Hinge[]
  loose: { name: string; title: string; purpose: string }[]
}

export interface WireEnd {
  unit: string
  pin: string
}

export interface WireLine {
  number: number
  id: string
  start: WireEnd
  end: WireEnd
  colour: string
  /** El color con el que está dibujado. */
  paint: string
  awg: number
  length: number
}

export interface Wiring {
  svg: string
  width: number
  wires: WireLine[]
  unwired: string[]
}

export interface Need {
  id: string
  title: string
  kind: 'component' | 'plug' | 'screw' | 'wire' | 'filament' | 'tool'
  amount: number
  unit: 'piece' | 'm' | 'g'
  uses: string[]
  owned: number
  missing: number
}

export interface Buy {
  item: string
  shop: string
  url: string
  /** Con cero, es la alternativa a otra oferta. */
  packs: number
  /** El dinero viaja como texto, sin pasar por coma flotante. */
  price: string
  currency: string
  cost: string
  covers: string[]
  seen: string
  old: boolean
}

export interface ShoppingList {
  needs: Need[]
  buys: Buy[]
  totals: { currency: string; cost: string }[]
  complete: boolean
  left_out: string[]
}

export interface ManualStep {
  number: number
  id: string
  title: string
  text: string
  tools: string[]
  places: { id: string; title: string; kind: 'part' | 'component' }[]
  screws: string[]
  wires: { number: number; id: string; joins: string; colour: string; length: number }[]
  /** Hay algo montado que dibujar. */
  drawn: boolean
}

export interface Manual {
  steps: ManualStep[]
  first_checks: { do: string; expect: string; powered: boolean }[]
}
