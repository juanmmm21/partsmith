import { type ReactNode, useEffect, useState } from 'react'
import { programUrl, sentence, wiringUrl } from '../api.ts'
import { changeLines, done, motorLine, named, PENDING, type Ready, sorted, type View, when, wireDetails } from '../project.ts'
import { projectLink } from '../route.ts'
import type { Angles, Hinge, Issue, MotorLoad, ProjectDetail, ProjectScene, Review, WireLine, Wiring } from '../types.ts'
import { Mark } from './Inspector.tsx'

/** Lo señalado: una línea del informe por su número, o un cuerpo, componente o cable por su nombre. */
export type Picked = { issue: number } | { name: string } | null

interface Props {
  project: ProjectDetail
  scene: ProjectScene | null
  review: Review | null
  view: View
  wiring: Wiring | null
  ready: Ready
  angles: Angles
  picked: Picked
  problem: string | null
  working: boolean
  onTurn: (joint: string, degrees: number) => void
  onReset: () => void
  onPick: (picked: Picked) => void
  onRestore: () => void
  onDelete: () => void
}

/** Versiones que se ven sin pedir más. */
const RECENT = 5

export function ProjectInspector(props: Props) {
  const { project, scene, review, view, wiring, ready, angles, picked, problem, working } = props
  const [asking, setAsking] = useState(false)
  const [all, setAll] = useState(false)
  useEffect(() => {
    setAsking(false)
    setAll(false)
  }, [project.id])
  const turning = scene?.joints.filter((joint) => joint.turns) ?? []
  const moved = turning.some((joint) => Math.abs((angles[joint.id] ?? joint.start) - joint.start) > 0.01)
  const latest = project.versions[0]?.version ?? project.version
  const recent = project.versions.filter(
    ({ version }, index) => all || index < RECENT || version === project.version,
  )
  return (
    <aside className="inspector" aria-label="Joints, checks and versions">
      {view === 'mounted' && turning.length > 0 && (
        <section>
          <header className="heading">
            <h2>Joints</h2>
            <button type="button" className="quiet" disabled={!moved} onClick={props.onReset}>Reset</button>
          </header>
          {turning.map((joint) => (
            <Joint
              key={joint.id}
              joint={joint}
              degrees={angles[joint.id] ?? joint.start}
              load={review ? review.motors.find((motor) => motor.joint === joint.id) ?? null : undefined}
              onTurn={(degrees) => props.onTurn(joint.id, degrees)}
            />
          ))}
        </section>
      )}
      <section aria-busy={!review}>
        <h2>Checks</h2>
        {review ? (
          <Checks review={review} scene={scene} wiring={wiring} ready={ready} picked={picked} onPick={props.onPick} />
        ) : (
          !problem && <p className="hint">Moving every joint to look for collisions…</p>
        )}
      </section>
      {view === 'wiring' && wiring && (
        <section>
          <header className="heading">
            <h2>Wires</h2>
            <a className="quiet" href={wiringUrl(project.id, project.version)} download>Save the diagram</a>
          </header>
          <Wires wiring={wiring} picked={picked} onPick={props.onPick} />
        </section>
      )}
      {scene && scene.bodies.length > 0 && (
        <section>
          <h2>What is in it</h2>
          <Contents scene={scene} picked={picked} onPick={props.onPick} />
        </section>
      )}
      {project.programmed.length > 0 && (
        <section>
          <h2>For the board</h2>
          <ul className="programs">
            {project.programmed.map((name) => (
              <li key={name}>
                <a className="quiet" href={programUrl(project.id, name, project.version)} download>{name}</a>
              </li>
            ))}
          </ul>
          <p className="hint">Keep both files in the same folder. The second one has the pins and the limits of this version.</p>
        </section>
      )}
      <section>
        <h2>Versions</h2>
        <ul className="versions">
          {recent.map((line) => {
            const here = line.version === project.version
            return (
              <li key={line.version}>
                <a
                  className="finding version"
                  href={projectLink(project.id, line.version === latest ? null : line.version)}
                  aria-current={here ? 'true' : undefined}
                >
                  <strong>{line.version}</strong>
                  <span>
                    {line.note ? sentence(line.note) : line.version === 1 ? 'First version.' : 'No note.'}
                    <small>{when(line.created)}</small>
                  </span>
                </a>
                {here && project.changes && (
                  <dl className="changes">
                    {changeLines(project.changes).map(({ what, names }) => (
                      <div key={what}>
                        <dt>{what}</dt>
                        <dd>{names}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </li>
            )
          })}
        </ul>
        {recent.length < project.versions.length && (
          <button type="button" className="quiet more" onClick={() => setAll(true)}>
            Show all {project.versions.length}
          </button>
        )}
        {asking ? (
          <div className="confirm" role="alertdialog" aria-label="Delete this project">
            <p>Delete it with all its versions? The parts stay in the workshop.</p>
            <div className="row">
              <button type="button" className="button danger" onClick={props.onDelete}>Delete</button>
              <button type="button" className="button" autoFocus onClick={() => setAsking(false)}>Keep</button>
            </div>
          </div>
        ) : (
          <button type="button" className="quiet" onClick={() => setAsking(true)}>Delete this project</button>
        )}
      </section>
      {(problem || project.version !== latest) && (
        <section className="files">
          {problem && <p className="problem" role="alert">{problem}</p>}
          {project.version !== latest && (
            <button type="button" className="button primary" disabled={working} onClick={props.onRestore}>
              Go back to version {project.version}
            </button>
          )}
        </section>
      )}
    </aside>
  )
}

interface JointProps {
  joint: Hinge
  degrees: number
  /** Sin definir mientras llega el informe; nulo si no la mueve un motor. */
  load: MotorLoad | null | undefined
  onTurn: (degrees: number) => void
}

function Joint({ joint, degrees, load, onTurn }: JointProps) {
  const detail = `load-${joint.id}`
  const filled = ((degrees - joint.low) / (joint.high - joint.low)) * 100
  return (
    <div className="hinge">
      <label className="control">
        <span>{named(joint.id)}</span>
        <output className="value">{Math.round(degrees)}°</output>
        <input
          type="range"
          min={joint.low}
          max={joint.high}
          step="any"
          value={degrees}
          aria-describedby={load ? detail : undefined}
          aria-valuetext={`${Math.round(degrees)} degrees`}
          style={{ '--filled': `${filled}%` } as React.CSSProperties}
          onChange={(event) => onTurn(Number(event.target.value))}
          onKeyDown={(event) => {
            // Con `step="any"` cada navegador decide cuánto mueve una flecha: aquí, un grado.
            const by = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key]
            if (!by) return
            event.preventDefault()
            onTurn(Math.min(joint.high, Math.max(joint.low, Math.round(degrees) + by)))
          }}
        />
      </label>
      {load !== null && <small id={detail}>{load ? motorLine(load) : '\u00a0'}</small>}
    </div>
  )
}

interface Picking {
  scene: ProjectScene | null
  picked: Picked
  onPick: (picked: Picked) => void
}

interface ChecksProps extends Picking {
  review: Review
  wiring: Wiring | null
  ready: Ready
}

function Checks({ review, scene, wiring, ready, picked, onPick }: ChecksProps) {
  const { serious, notes } = sorted(review.issues)
  const failed = new Set(review.issues.filter((issue) => issue.severity === 'error').map((issue) => issue.stage))
  const row = ({ issue, index }: { issue: Issue; index: number }) => (
    <IssueRow
      key={index}
      issue={issue}
      visible={
        issue.stage === 'shopping'
          ? ready.listed
          : issue.stage === 'build'
          ? ready.stepped
          : (scene !== null && isDrawn(issue, scene)) || (wiring !== null && isWired(issue, wiring))
      }
      picked={picked !== null && 'issue' in picked && picked.issue === index}
      onPick={(on) => onPick(on ? { issue: index } : null)}
    />
  )
  return (
    <>
      <ul className="findings">
        {serious.map(row)}
        {review.checked.filter((stage) => !failed.has(stage)).map((stage) => (
          <li key={stage}>
            <div className="finding"><Mark severity="ok" /><span>{done(stage, scene, review.standing)}.</span></div>
          </li>
        ))}
      </ul>
      {notes.length > 0 && (
        <Fold title={notes.length === 1 ? 'One thing to know' : `${notes.length} things to know`}>
          <ul className="findings">{notes.map(row)}</ul>
        </Fold>
      )}
      <Fold title={review.not_checked.length === 1 ? 'One thing nobody has checked' : `${review.not_checked.length} things nobody has checked`}>
        <p className="hint">partsmith does not verify these. Go over them before you buy or connect anything.</p>
        <ul className="unchecked">
          {review.not_checked.map((stage) => <li key={stage}>{PENDING[stage]}</li>)}
        </ul>
      </Fold>
    </>
  )
}

function Fold({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="fold">
      <summary>{title}</summary>
      {children}
    </details>
  )
}

function isDrawn(issue: Issue, scene: ProjectScene): boolean {
  return issue.about.some((name) =>
    scene.bodies.some((body) =>
      body.id === name
        ? body.elements.length > 0
        : body.elements.some((element) => element.name === name || element.component === name),
    ),
  )
}

function isWired(issue: Issue, wiring: Wiring): boolean {
  if (issue.stage !== 'wiring' && issue.stage !== 'power') return false
  return wiring.wires.some(({ id, start, end }) => [id, start.unit, end.unit].some((name) => issue.about.includes(name)))
}

function Wires({ wiring, picked, onPick }: Omit<Picking, 'scene'> & { wiring: Wiring }) {
  const row = (wire: WireLine) => {
    const here = picked !== null && 'name' in picked && picked.name === wire.id
    return (
      <li key={wire.id}>
        <button
          type="button"
          className="finding wire-line"
          aria-pressed={here}
          onClick={() => onPick(here ? null : { name: wire.id })}
        >
          <span className="wire-number" style={{ '--paint': wire.paint } as React.CSSProperties}>{wire.number}</span>
          <span>
            {wire.start.unit} {wire.start.pin} to {wire.end.unit} {wire.end.pin}
            <small>{wireDetails(wire)}</small>
          </span>
        </button>
      </li>
    )
  }
  return (
    <>
      <ul className="contents">{wiring.wires.map(row)}</ul>
      {wiring.unwired.length > 0 && <p className="hint">Without wires: {wiring.unwired.join(', ')}.</p>}
    </>
  )
}

interface IssueProps {
  issue: Issue
  visible: boolean
  picked: boolean
  onPick: (on: boolean) => void
}

function IssueRow({ issue, visible, picked, onPick }: IssueProps) {
  const body = (
    <>
      <Mark severity={issue.severity} />
      <span>{sentence(issue.message)}</span>
    </>
  )
  return (
    <li data-picked={picked}>
      {visible ? (
        <button type="button" className="finding" aria-pressed={picked} onClick={() => onPick(!picked)}>{body}</button>
      ) : (
        <div className="finding">{body}</div>
      )}
    </li>
  )
}

function Contents({ scene, picked, onPick }: Picking & { scene: ProjectScene }) {
  const isPicked = (name: string) => picked !== null && 'name' in picked && picked.name === name
  const toggle = (name: string) => onPick(isPicked(name) ? null : { name })
  return (
    <ul className="contents">
      {scene.bodies.map((body) => {
        const own = body.elements.find((element) => element.kind !== 'unit')
        return (
          <li key={body.id}>
            <div className="body">
              <button type="button" className="finding" aria-pressed={isPicked(body.id)} onClick={() => toggle(body.id)}>
                <strong>{named(body.id)}</strong>
                {own?.kind !== 'part' && <small>{own ? 'Room kept for its part' : 'No part yet'}</small>}
              </button>
              {own?.part && <a className="quiet" href={`#/part/${own.part}`}>Open part</a>}
            </div>
            <ul>
              {body.elements.filter((element) => element.kind === 'unit').map((element) => (
                <li key={element.name}>
                  <button
                    type="button"
                    className="finding"
                    aria-pressed={isPicked(element.name)}
                    onClick={() => toggle(element.name)}
                  >
                    {element.title}
                    <small>{sentence(element.purpose)}</small>
                  </button>
                </li>
              ))}
            </ul>
          </li>
        )
      })}
      {scene.loose.length > 0 && (
        <li>
          <div className="finding"><strong>Apart, on its cable</strong></div>
          <ul>
            {scene.loose.map((unit) => (
              <li key={unit.name}>
                <div className="finding">{unit.title}<small>{sentence(unit.purpose)}</small></div>
              </li>
            ))}
          </ul>
        </li>
      )}
    </ul>
  )
}
