import {
  AmbientLight,
  Box3,
  BufferGeometry,
  Color,
  DirectionalLight,
  EdgesGeometry,
  Float32BufferAttribute,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  MeshStandardMaterial,
  PerspectiveCamera,
  Scene,
  Vector3,
  WebGLRenderer,
} from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { STLLoader } from 'three/addons/loaders/STLLoader.js'
import { Rig, type Tone } from './rig.ts'
import type { Angles, ProjectScene, Vec3 } from './types.ts'

/** Un punto de la pieza y dónde cae en pantalla; `null` si no se ve. */
export type Project = (point: Vec3) => { x: number; y: number } | null

export interface Dimension {
  at: Vec3
  axis: 0 | 1 | 2
}

interface Palette {
  body: string
  edge: string
  grid: string
  gridStrong: string
}

const PALETTES: Record<'light' | 'dark', Palette> = {
  light: { body: '#e4e5e7', edge: '#1b1b1b', grid: '#e6e6e3', gridStrong: '#cfcfcb' },
  dark: { body: '#a9abae', edge: '#0b0b0b', grid: '#232323', gridStrong: '#3a3a3a' },
}

/**
 * La mesa: la pieza sobre la cama de la impresora a escala real. Solo dibuja cuando algo cambia,
 * para no gastar batería con la pestaña abierta.
 */
export class Viewer {
  private readonly renderer: WebGLRenderer
  private readonly scene = new Scene()
  private readonly camera = new PerspectiveCamera(28, 1, 1, 6000)
  private readonly controls: OrbitControls
  private readonly part = new Group()
  private readonly body = new MeshStandardMaterial({
    roughness: 0.85,
    metalness: 0,
    // Las caras, un pelo por detrás: si no, tapan a trozos sus propias aristas.
    polygonOffset: true,
    polygonOffsetFactor: 1.5,
    polygonOffsetUnits: 1.5,
  })
  private readonly edge = new LineBasicMaterial()
  private readonly grid = new LineBasicMaterial()
  private readonly gridStrong = new LineBasicMaterial()
  private readonly observer: ResizeObserver
  private readonly scheme = matchMedia('(prefers-color-scheme: dark)')
  private readonly calm = matchMedia('(prefers-reduced-motion: reduce)')
  private readonly canvas: HTMLCanvasElement
  private readonly onDraw: (project: Project) => void
  private frame = 0
  private flight = 0
  private loading = 0
  private bounds = new Box3()
  private rig: Rig | null = null
  private swing = 0

  constructor(canvas: HTMLCanvasElement, bed: Vec3, onDraw: (project: Project) => void) {
    this.canvas = canvas
    this.onDraw = onDraw
    this.renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true })
    this.camera.up.set(0, 0, 1)
    this.camera.position.set(300, -420, 300)
    this.controls = new OrbitControls(this.camera, canvas)
    this.controls.maxPolarAngle = Math.PI * 0.62
    this.controls.minDistance = 12
    this.controls.maxDistance = 1500
    // Con un dedo se desliza la página en el móvil; la pieza se gira con dos o arrastrando en
    // horizontal, que es lo que deja `pan-y`.
    canvas.style.touchAction = 'pan-y'
    this.controls.addEventListener('change', this.draw)
    this.controls.addEventListener('start', this.stopFlight)

    const sun = new DirectionalLight('#ffffff', 2.3)
    sun.position.set(-0.5, -0.7, 1.4)
    const fill = new DirectionalLight('#ffffff', 0.7)
    fill.position.set(1, 0.4, 0.3)
    this.scene.add(new AmbientLight('#ffffff', 1.1), sun, fill, this.part)
    this.addBed(bed)
    this.paint()
    this.scheme.addEventListener('change', this.paint)
    this.observer = new ResizeObserver(this.resize)
    this.observer.observe(canvas)
  }

  /** Enseña el STL. La cámara solo se mueve si la pieza es otra, no al cambiarle una medida. */
  async show(url: string, reframe: boolean): Promise<void> {
    const turn = ++this.loading
    const geometry = await readStl(url)
    if (turn !== this.loading) return geometry.dispose()
    geometry.computeBoundingBox()
    this.clearPart()
    this.bounds = geometry.boundingBox ?? new Box3()
    const centre = this.bounds.getCenter(new Vector3())
    this.part.position.set(-centre.x, -centre.y, 0)
    this.part.add(
      new Mesh(geometry, this.body),
      new LineSegments(new EdgesGeometry(geometry, 25), this.edge),
    )
    if (reframe) this.frameAll()
    this.draw()
  }

  /** Enseña un proyecto montado. Devuelve cuánto mide parado, o `null` si llegó otro antes. */
  async showScene(scene: ProjectScene, stl: (part: string) => string, reframe: boolean): Promise<Vec3 | null> {
    const turn = ++this.loading
    const parts = new Set(scene.bodies.flatMap((body) => body.elements.flatMap((element) => element.part ?? [])))
    const loaded = await Promise.all([...parts].map(async (part) => [part, await readStl(stl(part))] as const))
    if (turn !== this.loading) {
      for (const [, geometry] of loaded) geometry.dispose()
      return null
    }
    this.clearPart()
    this.rig = new Rig(scene, new Map(loaded))
    this.rig.paint(this.scheme.matches)
    this.bounds = this.rig.bounds()
    const centre = this.bounds.getCenter(new Vector3())
    this.part.position.set(-centre.x, -centre.y, -this.bounds.min.z)
    this.part.add(this.rig.root)
    if (reframe) this.frameAll()
    this.draw()
    return this.bounds.getSize(new Vector3()).toArray()
  }

  /** Lleva las articulaciones a esos grados, de golpe o acompañando con la vista. */
  pose(angles: Angles, smooth: boolean): void {
    cancelAnimationFrame(this.swing)
    const rig = this.rig
    if (!rig) return
    const from = { ...rig.angles }
    const start = performance.now()
    const step = (now: number): void => {
      const progress = smooth && !this.calm.matches ? Math.min(1, Math.max(0, now - start) / 480) : 1
      const eased = 1 - (1 - progress) ** 4
      rig.pose(Object.fromEntries(Object.entries(angles).map(([id, to]) => [id, (from[id] ?? to) + (to - (from[id] ?? to)) * eased])))
      this.draw()
      if (progress < 1) this.swing = requestAnimationFrame(step)
    }
    step(start)
  }

  highlight(names: string[], tone: Tone): void {
    this.rig?.highlight(names, tone)
    this.draw()
  }

  /** Las tres cotas, en las aristas de abajo y de la derecha, donde no pisan la pieza. */
  dimensions(): Dimension[] {
    if (this.bounds.isEmpty()) return []
    const { min, max } = this.bounds
    const gap = Math.max(4, this.bounds.getSize(new Vector3()).length() * 0.05)
    return [
      { axis: 0, at: [(min.x + max.x) / 2, min.y - gap, 0] },
      { axis: 1, at: [max.x + gap, (min.y + max.y) / 2, 0] },
      { axis: 2, at: [max.x + gap, max.y + gap, (min.z + max.z) / 2] },
    ]
  }

  /** Gira hasta tener delante un punto de la pieza. */
  lookAt(point: Vec3): void {
    const target = new Vector3(...point).add(this.part.position)
    const size = this.bounds.getSize(new Vector3()).length()
    const outwards = target.clone().sub(new Vector3(0, 0, size * 0.1))
    outwards.z = Math.max(outwards.z, size * 0.25)
    if (outwards.lengthSq() < 1) outwards.set(0.6, -1, 0.6)
    this.flyTo(target, target.clone().add(outwards.normalize().multiplyScalar(size * 2.2)))
  }

  frameAll(): void {
    const size = this.bounds.getSize(new Vector3())
    const target = new Vector3(0, 0, size.z * 0.45)
    const narrow = Math.min(1, this.camera.aspect)
    const distance = (Math.max(size.length(), 14) * 2.9) / Math.max(narrow, 0.45)
    const eye = new Vector3(0.62, -1, 0.66).normalize().multiplyScalar(distance).add(target)
    this.flyTo(target, eye)
  }

  dispose(): void {
    this.loading++
    cancelAnimationFrame(this.frame)
    cancelAnimationFrame(this.swing)
    this.stopFlight()
    this.observer.disconnect()
    this.scheme.removeEventListener('change', this.paint)
    this.controls.dispose()
    this.clearPart()
    this.renderer.dispose()
  }

  private readonly draw = (): void => {
    if (this.frame) return
    this.frame = requestAnimationFrame(() => {
      this.frame = 0
      this.renderer.render(this.scene, this.camera)
      this.onDraw(this.project)
    })
  }

  private readonly project: Project = (point) => {
    const at = new Vector3(...point).add(this.part.position).project(this.camera)
    if (at.z > 1) return null
    return {
      x: ((at.x + 1) / 2) * this.canvas.clientWidth,
      y: ((1 - at.y) / 2) * this.canvas.clientHeight,
    }
  }

  private readonly resize = (): void => {
    const { clientWidth: width, clientHeight: height } = this.canvas
    if (width === 0 || height === 0) return
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
    this.renderer.setSize(width, height, false)
    this.camera.aspect = width / height
    this.camera.updateProjectionMatrix()
    this.draw()
  }

  private readonly paint = (): void => {
    const palette = PALETTES[this.scheme.matches ? 'dark' : 'light']
    this.body.color = new Color(palette.body)
    this.edge.color = new Color(palette.edge)
    this.grid.color = new Color(palette.grid)
    this.gridStrong.color = new Color(palette.gridStrong)
    this.rig?.paint(this.scheme.matches)
    this.draw()
  }

  private readonly stopFlight = (): void => {
    cancelAnimationFrame(this.flight)
    this.flight = 0
  }

  private flyTo(target: Vector3, eye: Vector3): void {
    this.stopFlight()
    if (this.calm.matches) {
      this.controls.target.copy(target)
      this.camera.position.copy(eye)
      this.controls.update()
      this.draw()
      return
    }
    const fromTarget = this.controls.target.clone()
    const fromEye = this.camera.position.clone()
    const start = performance.now()
    const step = (now: number): void => {
      const progress = Math.min(1, Math.max(0, now - start) / 480)
      const eased = 1 - (1 - progress) ** 4
      this.controls.target.lerpVectors(fromTarget, target, eased)
      this.camera.position.lerpVectors(fromEye, eye, eased)
      this.controls.update()
      this.draw()
      this.flight = progress < 1 ? requestAnimationFrame(step) : 0
    }
    this.flight = requestAnimationFrame(step)
  }

  private addBed(bed: Vec3): void {
    const [width, depth] = bed
    const fine: number[] = []
    const strong: number[] = []
    const lines = (length: number, push: (at: number, into: number[]) => void) => {
      for (let at = 0; at <= length / 2 + 0.01; at += 10) {
        const into = at % 50 === 0 ? strong : fine
        push(at, into)
        if (at > 0) push(-at, into)
      }
      push(length / 2, strong)
      push(-length / 2, strong)
    }
    const [w, d] = [width / 2, depth / 2]
    lines(width, (x, into) => into.push(x, -d, 0, x, d, 0))
    lines(depth, (y, into) => into.push(-w, y, 0, w, y, 0))
    for (const [points, material] of [
      [fine, this.grid],
      [strong, this.gridStrong],
    ] as const) {
      const geometry = new BufferGeometry()
      geometry.setAttribute('position', new Float32BufferAttribute(points, 3))
      const mesh = new LineSegments(geometry, material)
      // Una pizca por debajo: en z = 0 parpadearía contra la base de la pieza.
      mesh.position.z = -0.15
      this.scene.add(mesh)
    }
  }

  private clearPart(): void {
    cancelAnimationFrame(this.swing)
    this.rig?.dispose()
    this.rig = null
    for (const child of [...this.part.children]) {
      if (child instanceof Mesh || child instanceof LineSegments) child.geometry.dispose()
      this.part.remove(child)
    }
  }
}

async function readStl(url: string): Promise<BufferGeometry> {
  const response = await fetch(url)
  if (!response.ok) throw new Error(`STL ${response.status}`)
  return new STLLoader().parse(await response.arrayBuffer())
}
