import { Vector3 } from 'three'
import { expect, test } from 'vitest'
import { PENDING, done, changeLines, litWires, named, projectVerdict, sorted, viewFor, when, wireDetails } from './project.ts'
import { Rig } from './rig.ts'
import { projectLink, readRoute } from './route.ts'
import type { Issue, ProjectScene, Review, WireLine } from './types.ts'

const HERE = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
const box = (name: string, pose = HERE) => ({
  name,
  kind: 'unit' as const,
  title: name,
  purpose: '',
  component: 'servo',
  part: null,
  pose,
  solids: [{ kind: 'box' as const, at: [10, 0, 0] as [number, number, number], size: [2, 2, 2] as [number, number, number] }],
})

/** Un poste que gira y, en su punta, otro brazo que gira tumbado. */
const scene: ProjectScene = {
  bodies: [
    { id: 'base', elements: [] },
    { id: 'post', elements: [] },
    { id: 'hand', elements: [box('tool')] },
  ],
  joints: [
    { id: 'pan', parent: 'base', child: 'post', turns: true, at: [0, 0, 50], axis: [0, 0, 1], low: -90, high: 90, start: 0 },
    { id: 'lift', parent: 'post', child: 'hand', turns: true, at: [100, 0, 0], axis: [0, 1, 0], low: 0, high: 90, start: 0 },
  ],
  loose: [],
}

const middle = (rig: Rig) => {
  const { x, y, z } = rig.bounds().getCenter(new Vector3())
  return [x, y, z].map((value) => Math.round(value * 1000) / 1000 + 0)
}

test('a joint carries everything that hangs from it', () => {
  const rig = new Rig(scene, new Map())
  // La caja arranca en z = 0 de su cuerpo, así que su centro queda un milímetro más arriba.
  expect(middle(rig)).toEqual([110, 0, 51])
  rig.pose({ pan: 90 })
  expect(middle(rig)).toEqual([0, 110, 51])
  // Regla de la mano derecha: levantar 90° sobre Y manda la X hacia abajo.
  rig.pose({ pan: 90, lift: 90 })
  expect(middle(rig)).toEqual([0, 101, 40])
  rig.pose({})
  expect(rig.angles).toEqual({ pan: 0, lift: 0 })
  expect(middle(rig)).toEqual([110, 0, 51])
})

test('the pose of a component is read by rows', () => {
  const quarter = [0, -1, 0, 5, 1, 0, 0, 0, 0, 0, 1, 7, 0, 0, 0, 1]
  const rig = new Rig({ bodies: [{ id: 'base', elements: [box('tool', quarter)] }], joints: [], loose: [] }, new Map())
  expect(middle(rig)).toEqual([5, 10, 8])
})

test('addresses are read back and nonsense opens the parts', () => {
  const id = '0123456789ab'
  expect(readRoute(projectLink(id))).toEqual({ section: 'projects', project: id, version: null })
  expect(readRoute(projectLink(id, 12))).toEqual({ section: 'projects', project: id, version: 12 })
  expect(readRoute('#/projects')).toEqual({ section: 'projects', project: null, version: null })
  expect(readRoute(`#/part/${id}`)).toEqual({ section: 'parts', part: id })
  for (const hash of ['', '#/project/../x', `#/project/${id}/0`]) {
    expect(readRoute(hash)).toEqual({ section: 'parts', part: null })
  }
})

const issue = (severity: Issue['severity']) => ({ severity, stage: 'assembly' }) as Issue
const review = (issues: Issue[], rest: Partial<Review> = {}): Review => ({
  ok: true,
  issues,
  checked: ['coherence', 'assembly'],
  not_checked: ['loads'],
  reach_mm: null,
  ...rest,
})

test('the verdict never says more than what was checked', () => {
  expect(projectVerdict(review([issue('warning')]))).toBe('No mistakes in what is checked')
  expect(projectVerdict(review([], { reach_mm: 254.9 }))).toBe('No mistakes in what is checked, reaches 255 mm')
  expect(projectVerdict(review([issue('error')], { reach_mm: 9 }))).toBe('One thing to fix')
  expect(projectVerdict(review([issue('error'), issue('error')]))).toBe('2 things to fix')
  expect(projectVerdict(review([], { checked: ['coherence'] }))).toBe('Nothing to mount yet')
})

test('a stage that went well says so, and not that it is pending', () => {
  for (const stage of ['coherence', 'assembly', 'wiring', 'power'] as const) expect(done(stage, null)).not.toBe(PENDING[stage])
})

test('issues keep their number when they are put in order', () => {
  const { serious, notes } = sorted([issue('note'), issue('warning'), issue('error')])
  expect(serious.map(({ index }) => index)).toEqual([2, 1])
  expect(notes.map(({ index }) => index)).toEqual([0])
})

test('names and changes read like words', () => {
  expect(named('base-turn')).toBe('Base turn')
  expect(changeLines({ added: ['units: sonar', 'datasheets: sonar'], changed: ['title'], removed: [] })).toEqual([
    { what: 'Added', names: 'sonar' },
    { what: 'Changed', names: 'title' },
  ])
  expect(when('not a date')).toBe('')
})

const wire = (id: string, from: string, to: string): WireLine => ({
  number: 1,
  id,
  start: { unit: from, pin: 'a' },
  end: { unit: to, pin: 'b' },
  colour: '',
  paint: '#000000',
  awg: 22,
  length: 150,
})

test('an issue lights the wires it names, or those of its components', () => {
  const wires = [wire('one', 'supply', 'board'), wire('two', 'board', 'servo')]
  expect([...litWires(['one', 'board'], wires)]).toEqual(['one'])
  expect([...litWires(['board'], wires)]).toEqual(['one', 'two'])
  expect([...litWires(['ghost'], wires)]).toEqual([])
  expect(wireDetails(wires[0]!)).toBe('Any colour, 22 AWG, 150 mm')
})

test('an issue opens the view where it can be seen', () => {
  const issue = (stage: Issue['stage'], angles = {}): Issue => ({ stage, severity: 'error', message: '', about: [], angles })
  expect(viewFor(issue('power'), 'mounted', true)).toBe('wiring')
  expect(viewFor(issue('power'), 'mounted', false)).toBe('mounted')
  expect(viewFor(issue('assembly'), 'wiring', true)).toBe('mounted')
  expect(viewFor(issue('wiring', { pan: 90 }), 'mounted', true)).toBe('mounted')
  expect(viewFor(issue('wiring', { pan: 90 }), 'wiring', true)).toBe('wiring')
})
