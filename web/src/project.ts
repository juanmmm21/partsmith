/** Los textos de un proyecto: lo que se ha comprobado, lo que no y qué ha cambiado. */

import type { Angles, Changes, Issue, ProjectScene, ProjectStage, Review, WireLine } from './types.ts'

/** Lo que quiere decir que una etapa haya salido sin errores. */
export function done(stage: ProjectStage, scene: ProjectScene | null): string {
  if (stage === 'coherence') return 'The plan does not contradict itself'
  if (stage === 'wiring') return 'The wires join the right pins, and none is known to be too short'
  if (stage === 'power') return 'The supply, connectors and wires carry the working current'
  if (stage !== 'assembly') return PENDING[stage]
  const moves = scene?.joints.some((joint) => joint.turns)
  return moves ? 'Nothing takes the same place, and every joint makes its full travel' : 'Nothing takes the same place'
}

export const PENDING: Record<ProjectStage, string> = {
  coherence: 'Whether the plan contradicts itself',
  assembly: 'Whether everything fits and moves',
  loads: 'Whether the motors can hold the weight',
  wiring: 'Pins, voltages and cable lengths',
  power: 'Whether the supply and the wires carry the current',
  firmware: 'Whether the firmware compiles and respects the joints',
  shopping: 'Whether the shopping list is complete',
  build: 'Assembly steps and first tests',
}

/** «base-turn» → «Base turn». */
export function named(id: string): string {
  const words = id.replaceAll('-', ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function projectVerdict(review: Review): string {
  const errors = review.issues.filter((issue) => issue.severity === 'error').length
  if (errors > 0) return errors === 1 ? 'One thing to fix' : `${errors} things to fix`
  if (!review.checked.includes('assembly')) return 'Nothing to mount yet'
  const reach = review.reach_mm === null ? '' : `, reaches ${Math.round(review.reach_mm)} mm`
  return `No mistakes in what is checked${reach}`
}

const RANK = { error: 0, warning: 1, note: 2, ok: 3 }

/** Lo que hay que mirar por un lado y lo que conviene saber por otro, cada uno con su número. */
export function sorted(issues: Issue[]) {
  const all = issues
    .map((issue, index) => ({ issue, index }))
    .sort((a, b) => RANK[a.issue.severity] - RANK[b.issue.severity])
  return {
    serious: all.filter(({ issue }) => RANK[issue.severity] <= RANK.warning),
    notes: all.filter(({ issue }) => RANK[issue.severity] > RANK.warning),
  }
}

export function startAngles(scene: ProjectScene): Angles {
  return Object.fromEntries(scene.joints.filter((joint) => joint.turns).map((joint) => [joint.id, joint.start]))
}

/** «bodies: foot» → «foot»; los nombres repetidos se dicen una vez. */
export function changeLines(changes: Changes): { what: string; names: string }[] {
  const rows = [
    { what: 'Added', from: changes.added },
    { what: 'Changed', from: changes.changed },
    { what: 'Removed', from: changes.removed },
  ]
  return rows
    .filter(({ from }) => from.length > 0)
    .map(({ what, from }) => ({
      what,
      names: [...new Set(from.map((entry) => entry.replace(/^\w+: /, '')))].join(', '),
    }))
}

const WHEN = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

export function when(created: string): string {
  const date = new Date(created)
  return Number.isNaN(date.getTime()) ? '' : WHEN.format(date)
}

export type View = 'mounted' | 'wiring'

/** Dónde se ve mejor un aviso. Uno con postura se entiende en los dos sitios: no se cambia. */
export function viewFor(issue: Issue, now: View, wired: boolean): View {
  if (issue.stage !== 'wiring' && issue.stage !== 'power') return 'mounted'
  if (!wired || Object.keys(issue.angles).length > 0) return now
  return 'wiring'
}

/** Lo que se enciende en el esquema: los cables nombrados y, si no hay ninguno, los de esas unidades. */
export function litWires(names: string[], wires: WireLine[]): Set<string> {
  const named = wires.filter((wire) => names.includes(wire.id))
  const lit = named.length > 0 ? named : wires.filter(({ start, end }) => names.includes(start.unit) || names.includes(end.unit))
  return new Set(lit.map((wire) => wire.id))
}

export function wireDetails({ colour, awg, length }: WireLine): string {
  return `${colour || 'Any colour'}, ${awg} AWG, ${Math.round(length)} mm`
}
