import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as api from './api.ts'
import { type Picked, ProjectInspector } from './components/ProjectInspector.tsx'
import { ProjectShelf } from './components/ProjectShelf.tsx'
import { type Highlight, type Pose, ProjectStage } from './components/ProjectStage.tsx'
import { Sections } from './components/Sections.tsx'
import { type Ready, startAngles, type View, viewFor, views } from './project.ts'
import { projectLink } from './route.ts'
import type {
  Issue,
  Manual,
  ProjectDetail,
  ProjectLine,
  ProjectScene,
  Review,
  ShoppingList,
  Wiring,
} from './types.ts'

const words = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong.')
const NOTHING: Highlight = { names: [], tone: 'focus' }

interface Props {
  project: string | null
  version: number | null
}

/** Los proyectos se planifican hablando con el asistente; aquí se ven, se mueven y se repasan. */
export function Projects({ project: wanted, version }: Props) {
  const [projects, setProjects] = useState<ProjectLine[] | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [open, setOpen] = useState<ProjectDetail | null>(null)
  const [scene, setScene] = useState<ProjectScene | null>(null)
  const [review, setReview] = useState<Review | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [working, setWorking] = useState(false)
  const [pose, setPose] = useState<Pose>({ angles: {}, smooth: false })
  const [picked, setPicked] = useState<Picked>(null)
  const [view, setView] = useState<View>('mounted')
  const [wiring, setWiring] = useState<Wiring | null>(null)
  const [list, setList] = useState<ShoppingList | null>(null)
  const [manual, setManual] = useState<Manual | null>(null)
  const [again, setAgain] = useState(0)

  const refresh = useCallback(async () => {
    try {
      setProjects(await api.getProjects())
      setFailure(null)
    } catch (error) {
      setFailure(words(error))
    }
  }, [])
  useEffect(() => void refresh(), [refresh])

  const id = wanted ?? projects?.[0]?.id ?? null
  useEffect(() => {
    // Sin proyecto en la dirección se abre el último, y la dirección pasa a decirlo.
    if (!wanted && id) location.replace(projectLink(id))
  }, [wanted, id])

  useEffect(() => {
    if (!wanted) return
    const turn = new AbortController()
    const { signal } = turn
    // Al abortar, lo que llegue tarde es de otro proyecto.
    const unless = (then: () => void) => {
      if (!signal.aborted) then()
    }
    setProblem(null)
    setLoading(true)
    const load = async () => {
      const detail = await api.getProject(wanted, version, signal)
      if (signal.aborted) return
      setOpen(detail)
      setReview(null)
      setPicked(null)
      const checks = api.getReview(wanted, detail.version, signal).then(
        (result) => unless(() => setReview(result)),
        (error: unknown) => unless(() => setProblem(words(error))),
      )
      const [drawn, wires, needed, steps] = await Promise.all([
        detail.drawable ? api.getScene(wanted, detail.version, signal) : null,
        detail.wired ? api.getWiring(wanted, detail.version, signal) : null,
        detail.listed ? api.getShopping(wanted, detail.version, signal) : null,
        detail.stepped ? api.getManual(wanted, detail.version, signal) : null,
      ])
      unless(() => {
        setScene(drawn)
        setWiring(wires)
        setList(needed)
        setManual(steps)
        // Otro proyecto puede no tener la vista en la que se estaba.
        const there = views({
          drawn: detail.drawable,
          wired: wires !== null,
          listed: needed !== null,
          stepped: steps !== null,
        })
        setView((last) => (there.includes(last) ? last : (there[0] ?? 'mounted')))
        setPose({ angles: drawn ? startAngles(drawn) : {}, smooth: false })
        setLoading(false)
      })
      await checks
    }
    load().catch((error: unknown) =>
      unless(() => {
        setLoading(false)
        setOpen((last) => (last?.id === wanted ? last : null))
        setProblem(words(error))
      }),
    )
    return () => turn.abort()
  }, [wanted, version, again])

  // El asistente cambia el proyecto en otra ventana: al volver a esta, se ve lo nuevo.
  const seen = useRef({ open, version })
  seen.current = { open, version }
  useEffect(() => {
    const look = async () => {
      try {
        const fresh = await api.getProjects()
        setProjects(fresh)
        setFailure(null)
        const { open, version } = seen.current
        const line = fresh.find((project) => project.id === open?.id)
        const known = open?.versions[0]?.version
        if (line && version === null && line.version !== known) setAgain((turn) => turn + 1)
      } catch {
        // Un vistazo de fondo que falla no quita lo que ya se está viendo.
      }
    }
    const back = () => void look()
    addEventListener('focus', back)
    return () => removeEventListener('focus', back)
  }, [])

  const ready: Ready = {
    drawn: open?.drawable ?? false,
    wired: wiring !== null,
    listed: list !== null,
    stepped: manual !== null,
  }

  const highlight = useMemo<Highlight>(() => {
    if (!picked) return NOTHING
    if ('name' in picked) return { names: [picked.name], tone: 'focus' }
    const issue = review?.issues[picked.issue]
    if (!issue) return NOTHING
    return { names: issue.about, tone: isSerious(issue) ? 'problem' : 'focus' }
  }, [picked, review])

  const pick = (next: Picked) => {
    setPicked(next)
    const issue = next && 'issue' in next ? review?.issues[next.issue] : undefined
    const angles = issue?.angles
    if (issue) setView((now) => viewFor(issue, now, ready))
    // El aviso solo nombra las articulaciones que importan: las demás, en su sitio.
    if (scene && angles && Object.keys(angles).length > 0) {
      setPose({ angles: { ...startAngles(scene), ...angles }, smooth: true })
    }
  }

  const restore = async () => {
    if (!open) return
    setWorking(true)
    setProblem(null)
    try {
      await api.restoreProject(open.id, open.version)
      await refresh()
      location.hash = projectLink(open.id)
    } catch (error) {
      setProblem(words(error))
    } finally {
      setWorking(false)
    }
  }

  const remove = async () => {
    if (!open) return
    try {
      await api.deleteProject(open.id)
      setOpen(null)
      setScene(null)
      await refresh()
      location.replace('#/projects')
    } catch (error) {
      setProblem(words(error))
    }
  }

  if (failure && !projects) {
    return (
      <main className="offline">
        <p>{failure}</p>
        <button type="button" className="button primary" onClick={() => void refresh()}>Try again</button>
      </main>
    )
  }
  if (!projects) return <main className="offline" aria-busy="true"><p className="visually-hidden">Loading</p></main>

  const latest = open?.versions[0]?.version
  return (
    <div className="app" data-empty={open === null}>
      <Sections current="projects" />
      {projects.length > 0 && <ProjectShelf projects={projects} current={wanted} />}
      <main>
        {open ? (
          <>
            <ProjectStage
              project={open}
              scene={scene}
              review={review}
              problem={open.drawable || !review || review.ok ? null : 'The plan contradicts itself. Fix that and it can be drawn.'}
              busy={loading}
              pose={pose}
              highlight={highlight}
              view={view}
              wiring={wiring}
              list={list}
              manual={manual}
              onView={setView}
              onPick={(name) => pick(name === null || (picked && 'name' in picked && picked.name === name) ? null : { name })}
            />
            <div className="composer closed request">
              <p title={open.request}>“{open.request}”</p>
              {latest !== undefined && open.version !== latest ? (
                <p>You are looking at version {open.version} of {latest}. <a href={projectLink(open.id)}>See the latest</a></p>
              ) : (
                <p>To change something, tell your assistant.</p>
              )}
            </div>
          </>
        ) : problem ? (
          <header className="welcome">
            <h1>That project is not here</h1>
            <p>{problem}</p>
            {projects.length > 0 && <p><a href="#/projects">Open the latest one</a></p>}
          </header>
        ) : (
          projects.length === 0 && <Empty />
        )}
      </main>
      {open && (
        <ProjectInspector
          project={open}
          scene={scene}
          review={review}
          view={view}
          wiring={wiring}
          ready={ready}
          angles={pose.angles}
          picked={picked}
          problem={problem}
          working={working}
          onTurn={(joint, degrees) => setPose(({ angles }) => ({ angles: { ...angles, [joint]: degrees }, smooth: false }))}
          onReset={() => scene && setPose({ angles: startAngles(scene), smooth: true })}
          onPick={pick}
          onRestore={() => void restore()}
          onDelete={() => void remove()}
        />
      )}
    </div>
  )
}

const isSerious = (issue: Issue) => issue.severity === 'error' || issue.severity === 'warning'

function Empty() {
  return (
    <header className="welcome">
      <h1>What do you want to build?</h1>
      <p>
        Ask your assistant for something with several parts, like a camera that turns or a tank level meter. It picks
        the components, and the project shows up here, mounted and checked.
      </p>
      <p>To connect it, for example in Claude Code:</p>
      <code>claude mcp add partsmith -- partsmith mcp</code>
    </header>
  )
}
