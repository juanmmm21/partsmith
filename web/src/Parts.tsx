import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from './api.ts'
import { Composer } from './components/Composer.tsx'
import { Connect } from './components/Connect.tsx'
import { Inspector } from './components/Inspector.tsx'
import { Sections } from './components/Sections.tsx'
import { Shelf } from './components/Shelf.tsx'
import { Stage } from './components/Stage.tsx'
import { type Connection, isReady, loadConnection, saveConnection } from './connection.ts'
import { shelve } from './format.ts'
import { readRoute } from './route.ts'
import type { DesignStep, ParamValue, Part, Vec3, Workshop } from './types.ts'

const words = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong.')
const aborted = (error: unknown) => error instanceof DOMException && error.name === 'AbortError'
const linked = () => {
  const route = readRoute(location.hash)
  return route.section === 'parts' ? route.part : null
}

/** `active` es que se está viendo: apartada, sigue diseñando pero no toca la dirección. */
export function Parts({ active }: { active: boolean }) {
  const [workshop, setWorkshop] = useState<Workshop | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [parts, setParts] = useState<Part[]>([])
  const [part, setPart] = useState<Part | null>(null)
  const [making, setMaking] = useState<string | null>(null)
  const [adjusting, setAdjusting] = useState(false)
  const [adjustProblem, setAdjustProblem] = useState<string | null>(null)
  const [step, setStep] = useState<DesignStep | null>(null)
  const [designProblem, setDesignProblem] = useState<string | null>(null)
  const [focus, setFocus] = useState<{ at: Vec3; turn: number } | null>(null)
  const [picked, setPicked] = useState<number | null>(null)
  const [connection, setConnection] = useState<Connection | null>(loadConnection)
  const [connecting, setConnecting] = useState(false)
  const adjustment = useRef<AbortController | null>(null)
  const pending = useRef<Record<string, ParamValue>>({})
  const designing = useRef<AbortController | null>(null)

  const visible = useRef(active)
  visible.current = active
  const address = useCallback((id: string | null) => {
    if (visible.current) history.replaceState(null, '', id ? `#/part/${id}` : location.pathname)
  }, [])

  const open = useCallback((next: Part | null) => {
    adjustment.current?.abort()
    pending.current = {}
    setAdjusting(false)
    setAdjustProblem(null)
    setPicked(null)
    setFocus(null)
    setPart(next)
    address(next?.id ?? null)
  }, [address])

  const load = useCallback(async () => {
    setFailure(null)
    try {
      const [shop, shelf] = await Promise.all([api.getWorkshop(), api.getParts()])
      const wanted = linked()
      // Un enlace a una pieza borrada no es un fallo: se abre la última.
      const chosen = wanted ? await api.getPart(wanted).catch(() => null) : null
      setWorkshop(shop)
      setParts(shelf)
      open(chosen ?? shelf[0] ?? null)
    } catch (error) {
      setFailure(words(error))
    }
  }, [open])

  useEffect(() => void load(), [load])
  useEffect(() => {
    const follow = () => {
      const id = linked()
      if (id) api.getPart(id).then(open).catch((error: unknown) => setDesignProblem(words(error)))
    }
    addEventListener('hashchange', follow)
    return () => removeEventListener('hashchange', follow)
  }, [open])

  // Al volver de los proyectos, la dirección vuelve a ser la de la pieza abierta.
  const current = useRef<string | null>(null)
  current.current = part?.id ?? null
  useEffect(() => {
    if (active && !linked() && current.current) address(current.current)
  }, [active, address])

  const arrive = (fresh: Part) => {
    setParts((shelf) => shelve(shelf, fresh))
    open(fresh)
  }

  const useTemplate = async (name: string) => {
    setMaking(name)
    setDesignProblem(null)
    try {
      arrive(await api.fromTemplate(name))
    } catch (error) {
      setDesignProblem(words(error))
    } finally {
      setMaking(null)
    }
  }

  const adjust = async (params: Record<string, ParamValue>) => {
    if (!part) return
    adjustment.current?.abort()
    const turn = new AbortController()
    adjustment.current = turn
    // Lo cambiado mientras se construía lo anterior no se pierde: va todo junto en la siguiente.
    pending.current = { ...pending.current, ...params }
    setAdjusting(true)
    setAdjustProblem(null)
    try {
      const fresh = await api.adjustPart(part.id, pending.current, turn.signal)
      if (adjustment.current !== turn) return
      pending.current = {}
      setPart(fresh)
      setPicked(null)
      setParts((shelf) => shelve(shelf, fresh))
      address(fresh.id)
    } catch (error) {
      if (aborted(error) || adjustment.current !== turn) return
      pending.current = {}
      setAdjustProblem(words(error))
      // Una copia nueva devuelve los mandos a la última medida que sí se construyó.
      setPart({ ...part, params: { ...part.params } })
    } finally {
      if (adjustment.current === turn) setAdjusting(false)
    }
  }

  const design = async (text: string, mustFit: string[], change: boolean) => {
    if (!connection) return
    const turn = new AbortController()
    designing.current = turn
    setDesignProblem(null)
    setStep({ step: 'designing', attempt: 1 })
    let wrong = ''
    const body = {
      request: text,
      provider: connection.provider,
      model: connection.model,
      must_fit: mustFit,
      previous: change ? (part?.id ?? null) : null,
    }
    try {
      for await (const next of api.designPart(body, connection.key, turn.signal)) {
        if (next.step === 'done') arrive(next.part)
        else if (next.step === 'error') setDesignProblem(api.sentence(next.error))
        // El aviso de fallo dura un instante: se guarda para enseñarlo mientras se corrige.
        else if (next.step === 'fixing') wrong = next.problems[0] ?? ''
        else setStep(next.step === 'designing' ? { ...next, wrong } : next)
      }
    } catch (error) {
      if (!aborted(error)) setDesignProblem(words(error))
    } finally {
      setStep(null)
    }
  }

  const pick = (index: number) => {
    const at = part?.report.findings[index]?.at
    setPicked(index)
    if (at) setFocus((last) => ({ at, turn: (last?.turn ?? 0) + 1 }))
  }

  const remove = async () => {
    if (!part) return
    try {
      await api.deletePart(part.id)
      const rest = parts.filter((item) => item.design !== part.design)
      setParts(rest)
      open(rest[0] ?? null)
    } catch (error) {
      setAdjustProblem(words(error))
    }
  }

  if (failure) {
    return (
      <main className="offline" hidden={!active}>
        <p>{failure}</p>
        <button type="button" className="button primary" onClick={() => void load()}>Try again</button>
      </main>
    )
  }
  if (!workshop) return <main className="offline" hidden={!active} aria-busy="true"><p className="visually-hidden">Loading</p></main>

  const provider = workshop.providers.find((item) => item.name === connection?.provider)
  const ready = isReady(connection, workshop.providers)
  return (
    <div className="app" data-empty={part === null} hidden={!active}>
      <Sections current="parts" />
      <Shelf
        parts={parts}
        templates={workshop.templates}
        current={part?.design ?? null}
        busy={making}
        onOpen={open}
        onTemplate={(name) => void useTemplate(name)}
      />
      <main>
        {part === null && (
          <header className="welcome">
            <h1>What do you need to print?</h1>
            <p>Say what it is for and what goes inside. You get it measured and ready for the {workshop.printer.name}.</p>
          </header>
        )}
        <Stage
          part={part}
          bed={workshop.printer.bed}
          busy={adjusting || making !== null || step !== null}
          focus={focus}
          onPick={pick}
        />
        <Composer
          part={part}
          components={workshop.components}
          sandbox={workshop.sandbox}
          connected={ready ? connection.model || provider?.title || null : null}
          step={step}
          problem={designProblem}
          onSend={(text, mustFit, change) => void design(text, mustFit, change)}
          onStop={() => designing.current?.abort()}
          onConnect={() => setConnecting(true)}
        />
      </main>
      {part && (
        <Inspector
          part={part}
          picked={picked}
          problem={adjustProblem}
          onChange={(params) => void adjust(params)}
          onPick={pick}
          onDelete={() => void remove()}
        />
      )}
      <Connect
        open={connecting}
        providers={workshop.providers}
        connection={connection}
        onClose={() => setConnecting(false)}
        onSave={(next) => {
          saveConnection(next)
          setConnection(next)
          setConnecting(false)
        }}
      />
    </div>
  )
}
