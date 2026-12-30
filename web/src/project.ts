/** Los textos de un proyecto: lo que se ha comprobado, lo que no y qué ha cambiado. */

import type { Angles, Buy, Changes, Issue, MotorLoad, Need, ProjectScene, ProjectStage, Review, ShoppingList, Standing, WireLine } from './types.ts'

/** Lo que quiere decir que una etapa haya salido sin errores. */
export function done(stage: ProjectStage, scene: ProjectScene | null, standing: Standing[] = []): string {
  if (stage === 'coherence') return 'The plan does not contradict itself'
  if (stage === 'wiring') return 'The wires join the right pins, and none is known to be too short'
  if (stage === 'power') return 'The supply, connectors and wires carry the working current'
  if (stage === 'build') return 'The steps can be done in that order'
  if (stage === 'loads') return 'The motors can lift the weight in every pose'
  if (stage === 'stability') return `It does not tip over by itself${leans(standing)}`
  if (stage === 'firmware') return 'The program ran on a simulated board without mistakes'
  if (stage === 'shopping') return 'What to buy is counted from the plan'
  if (stage !== 'assembly') return PENDING[stage]
  const moves = scene?.joints.some((joint) => joint.turns)
  return moves ? 'Nothing takes the same place, and every joint makes its full travel' : 'Nothing takes the same place'
}

/** Lo que aguanta inclinado lo que antes vuelca. */
function leans(standing: Standing[]): string {
  const least = Math.min(...standing.map(({ tilt_deg }) => tilt_deg ?? Infinity))
  // Hacia abajo: nunca se dice que aguanta más de lo calculado.
  return Number.isFinite(least) ? `, and can lean up to ${Math.floor(least)}°` : ''
}

export const PENDING: Record<ProjectStage, string> = {
  coherence: 'Whether the plan contradicts itself',
  assembly: 'Whether everything fits and moves',
  loads: 'Whether the motors can hold the weight',
  stability: 'Whether it stands without tipping over',
  wiring: 'Pins, voltages and cable lengths',
  power: 'Whether the supply and the wires carry the current',
  firmware: 'Whether the program of the board does what it should',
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

/** Lo que carga un motor, en una línea: lo que pide el peso y lo que puede sostener. */
export function motorLine({ torque, holds, rated }: MotorLoad): string {
  if (torque < 0.0005) return 'No weight to lift'
  const asked = `${torque < 0.01 ? 'Under 0.01' : `Up to ${figures(torque)}`} N·m of weight`
  if (holds === null) return `${asked}, motor strength unknown`
  return `${asked}, ${rated ? 'holds' : 'holds about'} ${figures(holds)}`
}

function figures(torque: number): string {
  return new Intl.NumberFormat('en-GB', { maximumSignificantDigits: 2 }).format(torque)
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

export type View = 'mounted' | 'wiring' | 'shopping' | 'steps'

export interface Ready {
  drawn: boolean
  wired: boolean
  listed: boolean
  stepped: boolean
}

/** Las vistas que hay para un proyecto. Sin nada más que enseñar, queda la mesa vacía. */
export function views({ drawn, wired, listed, stepped }: Ready): View[] {
  const extra: [View, boolean][] = [['wiring', wired], ['shopping', listed], ['steps', stepped]]
  const there = extra.filter(([, has]) => has).map(([view]) => view)
  return drawn || there.length === 0 ? ['mounted', ...there] : there
}

/** Dónde se ve mejor un aviso. Uno con postura se entiende en los dos sitios: no se cambia. */
export function viewFor(issue: Issue, now: View, { wired, listed, stepped }: Ready): View {
  if (issue.stage === 'shopping') return listed ? 'shopping' : now
  if (issue.stage === 'build') return stepped ? 'steps' : now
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

export function money(amount: string, currency: string): string {
  return new Intl.NumberFormat('en-GB', { style: 'currency', currency }).format(Number(amount))
}

export function quantity(amount: number, unit: Need['unit']): string {
  if (unit === 'piece') return String(amount)
  return `${new Intl.NumberFormat('en-GB', { maximumFractionDigits: unit === 'm' ? 2 : 0 }).format(amount)} ${unit}`
}

/** «3 × €14.50», o solo el precio si es uno. */
export function order({ packs, price, currency }: Buy): string {
  return packs === 1 ? money(price, currency) : `${packs} × ${money(price, currency)}`
}

const DAY = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

export function seenOn({ seen }: Buy): string {
  return DAY.format(new Date(seen))
}

/** La lista partida como se usa: qué pedir, qué buscar aún y qué no hace falta comprar. */
export function shelves({ needs, buys }: ShoppingList) {
  return {
    order: buys.filter((buy) => buy.packs > 0),
    spare: buys.filter((buy) => buy.packs === 0),
    find: needs.filter((need) => need.missing > 0),
    have: needs.filter((need) => need.owned > 0 && need.missing === 0 && need.owned >= need.amount),
  }
}
