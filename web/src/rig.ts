import {
  Box3,
  BoxGeometry,
  type BufferGeometry,
  Color,
  CylinderGeometry,
  EdgesGeometry,
  Group,
  LineBasicMaterial,
  LineSegments,
  Matrix4,
  Mesh,
  MeshStandardMaterial,
  Vector3,
} from 'three'
import type { Angles, Hinge, ProjectScene, SceneElement, Solid } from './types.ts'

/** `focus` aparta todo lo demás; `problem` pinta de rosa lo que se nombra. */
export type Tone = 'focus' | 'problem'

interface Look {
  face: string
  edge: string
  opacity: number
  edgeOpacity: number
}

const LOOKS: Record<'light' | 'dark', Record<SceneElement['kind'], Look>> = {
  light: {
    part: { face: '#e4e5e7', edge: '#1b1b1b', opacity: 1, edgeOpacity: 1 },
    unit: { face: '#4a4a4a', edge: '#0f0f0f', opacity: 1, edgeOpacity: 1 },
    space: { face: '#8d8d8a', edge: '#1b1b1b', opacity: 0.16, edgeOpacity: 0.4 },
  },
  dark: {
    part: { face: '#a9abae', edge: '#0b0b0b', opacity: 1, edgeOpacity: 1 },
    unit: { face: '#dcdbd4', edge: '#0b0b0b', opacity: 1, edgeOpacity: 1 },
    space: { face: '#ffffff', edge: '#f3f2ec', opacity: 0.08, edgeOpacity: 0.35 },
  },
}
const PROBLEM = '#ff4f9a'
const ASIDE = 0.12

interface Piece {
  /** Todo lo que puede nombrarlo en el informe: él, su cuerpo o el componente que es. */
  names: Set<string>
  kind: SceneElement['kind']
  face: MeshStandardMaterial
  edge: LineBasicMaterial
}

/**
 * El proyecto montado. Cada cuerpo cuelga de su articulación, así que girar una arrastra todo lo
 * que lleva detrás sin volver a calcular nada.
 */
export class Rig {
  readonly root = new Group()
  angles: Angles = {}
  private readonly hinges = new Map<string, { joint: Hinge; axis: Vector3; group: Group }>()
  private readonly pieces: Piece[] = []
  private readonly geometries = new Set<BufferGeometry>()
  private dark = false
  private named: { names: string[]; tone: Tone } = { names: [], tone: 'focus' }

  constructor(scene: ProjectScene, parts: Map<string, BufferGeometry>) {
    for (const geometry of parts.values()) this.geometries.add(geometry)
    const bodies = new Map<string, Group>()
    for (const body of scene.bodies) {
      const group = new Group()
      for (const element of body.elements) group.add(this.build(element, body.id, parts))
      bodies.set(body.id, group)
    }
    const held = new Set<string>()
    for (const joint of scene.joints) {
      const [parent, child] = [bodies.get(joint.parent), bodies.get(joint.child)]
      if (!parent || !child) continue
      child.position.set(...joint.at)
      parent.add(child)
      held.add(joint.child)
      if (joint.turns) this.hinges.set(joint.id, { joint, axis: new Vector3(...joint.axis), group: child })
    }
    for (const [id, group] of bodies) if (!held.has(id)) this.root.add(group)
    this.pose({})
  }

  /** La articulación que no se nombra vuelve a su posición de partida. */
  pose(angles: Angles): void {
    for (const [id, { joint, axis, group }] of this.hinges) {
      const degrees = angles[id] ?? joint.start
      this.angles[id] = degrees
      group.quaternion.setFromAxisAngle(axis, (degrees * Math.PI) / 180)
    }
  }

  bounds(): Box3 {
    this.root.updateMatrixWorld(true)
    return new Box3().setFromObject(this.root, true)
  }

  highlight(names: string[], tone: Tone): void {
    this.named = { names, tone }
    this.colour()
  }

  paint(dark: boolean): void {
    this.dark = dark
    this.colour()
  }

  dispose(): void {
    this.root.removeFromParent()
    for (const geometry of this.geometries) geometry.dispose()
    for (const { face, edge } of this.pieces) {
      face.dispose()
      edge.dispose()
    }
  }

  private colour(): void {
    const looks = LOOKS[this.dark ? 'dark' : 'light']
    const { names, tone } = this.named
    const known = names.filter((name) => this.pieces.some((piece) => piece.names.has(name)))
    for (const { names: mine, kind, face, edge } of this.pieces) {
      const look = looks[kind]
      const chosen = known.some((name) => mine.has(name))
      const wrong = chosen && tone === 'problem'
      const fade = known.length > 0 && !chosen && tone === 'focus' ? ASIDE : 1
      face.color = new Color(wrong ? PROBLEM : look.face)
      edge.color = new Color(look.edge)
      face.opacity = (wrong && kind === 'space' ? 0.4 : look.opacity) * fade
      edge.opacity = look.edgeOpacity * fade
      face.transparent = face.opacity < 1
      edge.transparent = edge.opacity < 1
      // Lo translúcido no puede tapar lo que lleva dentro.
      face.depthWrite = !face.transparent
      face.needsUpdate = true
      edge.needsUpdate = true
    }
  }

  private build(element: SceneElement, body: string, parts: Map<string, BufferGeometry>): Group {
    const group = new Group()
    // `set` recibe la matriz por filas, igual que llega.
    group.applyMatrix4(new Matrix4().set(...(element.pose as Parameters<Matrix4['set']>)))
    const face = new MeshStandardMaterial({
      roughness: 0.85,
      metalness: 0,
      polygonOffset: true,
      polygonOffsetFactor: 1.5,
      polygonOffsetUnits: 1.5,
    })
    const edge = new LineBasicMaterial()
    const names = new Set([element.name, body, ...(element.component ? [element.component] : [])])
    this.pieces.push({ names, kind: element.kind, face, edge })
    const made = element.part ? parts.get(element.part) : undefined
    for (const geometry of made ? [made] : element.solids.map(shape)) {
      const lines = new EdgesGeometry(geometry, 25)
      this.geometries.add(geometry).add(lines)
      group.add(new Mesh(geometry, face), new LineSegments(lines, edge))
    }
    return group
  }
}

/** Cajas y cilindros van centrados en X e Y y arrancan en la z de `at`. */
function shape(solid: Solid): BufferGeometry {
  const [x, y, z] = solid.at
  if (solid.kind === 'box') {
    return new BoxGeometry(...solid.size).translate(x, y, z + solid.size[2] / 2)
  }
  const { diameter, height } = solid
  return new CylinderGeometry(diameter / 2, diameter / 2, height, 48)
    .rotateX(Math.PI / 2)
    .translate(x, y, z + height / 2)
}
