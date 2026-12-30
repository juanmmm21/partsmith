import { useId, useMemo, useRef, useState } from 'react'
import { grouped } from '../format.ts'
import type { Component, DesignStep, Part } from '../types.ts'
import { ArrowUp, Check, Close, Plus, Spark, Stop } from './icons.tsx'

interface Props {
  part: Part | null
  components: Component[]
  sandbox: boolean
  connected: string | null
  step: DesignStep | null
  problem: string | null
  onSend: (text: string, mustFit: string[], change: boolean) => void
  onStop: () => void
  onConnect: () => void
}

export function Composer({ part, components, sandbox, connected, step, problem, onSend, onStop, onConnect }: Props) {
  const [text, setText] = useState('')
  const [holding, setHolding] = useState<string[]>([])
  const [change, setChange] = useState(true)
  const menu = useRef<HTMLDivElement>(null)
  const menuId = useId()
  const groups = useMemo(() => grouped(components), [components])
  const working = step !== null
  const changing = part !== null && change

  const send = () => {
    if (!text.trim() || working) return
    if (!connected) return onConnect()
    onSend(text.trim(), changing ? [] : holding, changing)
  }

  if (!sandbox) {
    return (
      <div className="composer closed">
        <p>
          Ready-made parts work. To design new ones, install bubblewrap on this computer and run{' '}
          <code>partsmith doctor</code>.
        </p>
      </div>
    )
  }
  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault()
        send()
      }}
    >
      {(step || problem) && (
        <p className="progress" role={problem ? 'alert' : 'status'} data-problem={problem !== null}>
          {problem ?? (step && describe(step))}
        </p>
      )}
      {part && (
        <div className="mode" role="group" aria-label="What to do">
          <button type="button" aria-pressed={change} onClick={() => setChange(true)}>Change this part</button>
          <button type="button" aria-pressed={!change} onClick={() => setChange(false)}>New part</button>
        </div>
      )}
      <textarea
        aria-label={changing ? 'What to change' : 'Describe the part'}
        placeholder={changing ? 'Make the base 10 mm longer' : 'A wall mount for an ultrasonic sensor, two M3 screws'}
        rows={2}
        maxLength={4000}
        value={text}
        disabled={working}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
          event.preventDefault()
          send()
        }}
      />
      <div className="tools">
        {!changing && (
          <>
            {holding.map((name) => (
              <button
                key={name}
                type="button"
                className="chip on"
                aria-label={`Remove ${title(components, name)}`}
                onClick={() => setHolding(holding.filter((item) => item !== name))}
              >
                {title(components, name)}
                <Close />
              </button>
            ))}
            <button type="button" className="chip" popoverTarget={menuId}>
              <Plus />
              {holding.length > 0 ? 'Add' : 'Must hold'}
            </button>
            <div id={menuId} ref={menu} popover="auto" className="menu">
              {groups.map((group) => (
                <section key={group.title} aria-label={group.title}>
                  <h3>{group.title}</h3>
                  {group.items.map((component) => {
                    const on = holding.includes(component.name)
                    return (
                      <button
                        key={component.name}
                        type="button"
                        aria-pressed={on}
                        onClick={() => {
                          setHolding(on ? holding.filter((item) => item !== component.name) : [...holding, component.name])
                          menu.current?.hidePopover()
                        }}
                      >
                        <span>
                          <strong>{component.title}</strong>
                          <small>{component.size.map((side) => Math.round(side * 10) / 10).join(' × ')} mm</small>
                        </span>
                        {on && <Check />}
                      </button>
                    )
                  })}
                </section>
              ))}
            </div>
          </>
        )}
        <div className="end">
          <button type="button" className="chip" onClick={onConnect}>
            <Spark />
            <span className="clip">{connected ?? 'Connect your AI'}</span>
          </button>
          {working ? (
            <button type="button" className="send" aria-label="Stop" onClick={onStop}><Stop /></button>
          ) : (
            <button type="submit" className="send" aria-label="Design it" disabled={!text.trim()}><ArrowUp /></button>
          )}
        </div>
      </div>
    </form>
  )
}

const title = (components: Component[], name: string) =>
  components.find((component) => component.name === name)?.title ?? name

function describe(step: DesignStep): string {
  switch (step.step) {
    case 'designing':
      if (step.attempt === 1) return 'Writing the design…'
      return `Try ${step.attempt}. To correct: ${step.wrong || 'it did not pass the checks'}`
    case 'building':
      return 'Building and measuring it…'
    default:
      return 'Finishing…'
  }
}
