import { useEffect, useRef, useState } from 'react'
import { drawingUrl, fileUrl } from '../api.ts'
import { size } from '../format.ts'
import { money, projectVerdict, shelves, type View, views } from '../project.ts'
import type { Tone } from '../rig.ts'
import type { Angles, Manual, ProjectDetail, ProjectScene, Review, ShoppingList, Vec3, Wiring } from '../types.ts'
import { useViewer } from '../useViewer.ts'
import { Frame } from './icons.tsx'
import { ShoppingSheet } from './ShoppingSheet.tsx'
import { StepsSheet } from './StepsSheet.tsx'
import { WiringSheet } from './WiringSheet.tsx'

/** La mesa de trabajo, más grande que la cama: un proyecto no tiene que caber en la impresora. */
const TABLE: Vec3 = [600, 600, 0]

export interface Pose {
  angles: Angles
  /** De golpe al arrastrar un mando; acompañado al saltar a una postura. */
  smooth: boolean
}

export interface Highlight {
  names: string[]
  tone: Tone
}

interface Props {
  project: ProjectDetail
  scene: ProjectScene | null
  review: Review | null
  problem: string | null
  busy: boolean
  pose: Pose
  highlight: Highlight
  view: View
  wiring: Wiring | null
  list: ShoppingList | null
  manual: Manual | null
  onView: (view: View) => void
  onPick: (name: string | null) => void
}

const TITLES: Record<View, string> = { mounted: 'Mounted', wiring: 'Wiring', shopping: 'Shopping', steps: 'Steps' }

export function ProjectStage(props: Props) {
  const { project, scene, review, problem, busy, pose, highlight, view, wiring, list, manual } = props
  const there = views({
    drawn: project.drawable,
    wired: wiring !== null,
    listed: list !== null,
    stepped: manual !== null,
  })
  const canvas = useRef<HTMLCanvasElement>(null)
  const shown = useRef<string | null>(null)
  const [measured, setMeasured] = useState<Vec3 | null>(null)
  const { viewer, state, giveUp } = useViewer(canvas, TABLE)
  const latest = useRef({ pose, highlight })
  latest.current = { pose, highlight }

  useEffect(() => {
    if (state !== 'ready' || !scene || !viewer.current) return
    const current = viewer.current
    let alive = true
    const isNew = shown.current !== project.id
    if (isNew) setMeasured(null)
    current
      .showScene(scene, (part) => fileUrl(part, 'stl'), isNew)
      .then((extent) => {
        if (!alive || !extent) return
        shown.current = project.id
        setMeasured(scene.bodies.some((body) => body.elements.length > 0) ? extent : null)
        // Lo que se movió o señaló mientras cargaba se aplica ahora.
        current.pose(latest.current.pose.angles, false)
        current.highlight(latest.current.highlight.names, latest.current.highlight.tone)
      })
      .catch(() => alive && giveUp())
    return () => {
      alive = false
    }
  }, [scene, state])

  useEffect(() => viewer.current?.pose(pose.angles, pose.smooth), [pose])
  useEffect(() => viewer.current?.highlight(highlight.names, highlight.tone), [highlight])

  return (
    <section className="stage" aria-label="Project" aria-busy={busy}>
      <header className="figure">
        <h1>{project.title}</h1>
        {view === 'wiring' ? (
          <p className="measure">
            {wiring ? wiring.wires.length : '\u00a0'}
            {wiring && <span>{wiring.wires.length === 1 ? ' wire' : ' wires'}</span>}
          </p>
        ) : view === 'shopping' ? (
          list && <Cost list={list} />
        ) : view === 'steps' ? (
          manual && (
            <p className="measure">{manual.steps.length}<span>{manual.steps.length === 1 ? ' step' : ' steps'}</span></p>
          )
        ) : (
          project.drawable && (
            <p className="measure">
              {measured ? size(measured.map(Math.round) as Vec3) : '\u00a0'}
              {measured && <span> mm</span>}
            </p>
          )
        )}
        <p className="gist">{review ? projectVerdict(review) : 'Checking it…'}</p>
        {there.length > 1 && (
          <div className="mode views" role="group" aria-label="What to look at">
            {there.map((name) => (
              <button key={name} type="button" aria-pressed={view === name} onClick={() => props.onView(name)}>
                {TITLES[name]}
              </button>
            ))}
          </div>
        )}
      </header>
      {view === 'wiring' && wiring && (
        <WiringSheet key={project.id} title={project.title} wiring={wiring} highlight={highlight} onPick={props.onPick} />
      )}
      {view === 'shopping' && list && <ShoppingSheet key={project.id} title={project.title} list={list} />}
      {view === 'steps' && manual && <StepsSheet key={project.id} project={project} manual={manual} />}
      {/* La mesa sigue montada detrás: volver a ella no la carga otra vez ni pierde el encuadre. */}
      <div className="bed" data-busy={busy} data-behind={view !== 'mounted'}>
        {state === 'flat' ? (
          project.drawable && <img src={drawingUrl(project.id, project.version)} alt={`Drawing of ${project.title}`} />
        ) : (
          <canvas
            ref={canvas}
            role="img"
            aria-label={project.drawable ? `${project.title}, 3D view you can turn` : 'Empty table'}
          />
        )}
        {!project.drawable && !busy && (
          <p className="nothing">{problem ?? 'There is nothing to draw yet. The bodies come later in the plan.'}</p>
        )}
        {scene && state === 'ready' && project.drawable && (
          <button
            type="button"
            className="icon-button reframe"
            aria-label="Center the project"
            onClick={() => viewer.current?.frameAll()}
          >
            <Frame />
          </button>
        )}
      </div>
    </section>
  )
}

/** Lo que cuesta. Mientras falte algo, es lo que cuesta hasta ahora. */
function Cost({ list }: { list: ShoppingList }) {
  const missing = shelves(list).find.length
  if (list.totals.length === 0) {
    return missing > 0 && <p className="measure">{missing}<span>{missing === 1 ? ' thing to find' : ' things to find'}</span></p>
  }
  return (
    <p className="measure">
      {list.totals.map(({ cost, currency }) => money(cost, currency)).join(' + ')}
      {!list.complete && <span> so far</span>}
    </p>
  )
}
