import { useEffect, useRef, useState } from 'react'
import { fileUrl, sentence } from '../api.ts'
import { decimals } from '../format.ts'
import type { Finding, ParamSpec, ParamValue, Part, Severity } from '../types.ts'
import { Alert, Check, Download, Trash } from './icons.tsx'

interface Props {
  part: Part
  picked: number | null
  problem: string | null
  onChange: (params: Record<string, ParamValue>) => void
  onPick: (index: number) => void
  onDelete: () => void
}

export function Inspector({ part, picked, problem, onChange, onPick, onDelete }: Props) {
  const [asking, setAsking] = useState(false)
  useEffect(() => setAsking(false), [part.design])
  const controls = Object.entries(part.specs)
  return (
    <aside className="inspector" aria-label="Measurements and checks">
      {controls.length > 0 && (
        <section>
          <h2>Measurements</h2>
          {controls.map(([name, spec]) => (
            <Control
              key={`${part.design}-${name}`}
              name={name}
              spec={spec}
              value={part.params[name] ?? spec.value}
              onChange={(value) => onChange({ [name]: value })}
            />
          ))}
          {problem && <p className="problem" role="alert">{problem}</p>}
        </section>
      )}
      <section>
        <h2>Checks</h2>
        <ul className="findings">
          {order(part.report.findings).map(({ finding, index }) => (
            <FindingRow
              key={index}
              finding={finding}
              picked={picked === index}
              onPick={() => onPick(index)}
            />
          ))}
        </ul>
      </section>
      <section className="files">
        <a className="button primary" href={fileUrl(part.id, 'stl')} download>
          <Download />
          Download STL
        </a>
        <div className="row">
          <a className="button" href={fileUrl(part.id, 'step')} download>STEP</a>
          <a className="button" href={fileUrl(part.id, 'py')} download>Script</a>
          <button type="button" className="icon-button" aria-label="Delete this part" onClick={() => setAsking(true)}>
            <Trash />
          </button>
        </div>
        {asking && (
          <div className="confirm" role="alertdialog" aria-label="Delete this part">
            <p>Delete it with every measurement you tried?</p>
            <div className="row">
              <button type="button" className="button danger" onClick={onDelete}>Delete</button>
              <button type="button" className="button" autoFocus onClick={() => setAsking(false)}>Keep</button>
            </div>
          </div>
        )}
      </section>
    </aside>
  )
}

const RANK = { error: 0, warning: 1, note: 2, ok: 3 }

function order(findings: Finding[]) {
  return findings
    .map((finding, index) => ({ finding, index }))
    .sort((a, b) => RANK[a.finding.severity] - RANK[b.finding.severity])
}

const SEVERITY = { ok: 'Correct', note: 'Advice', warning: 'Warning', error: 'Error' }

export function Mark({ severity }: { severity: Severity }) {
  return (
    <span className="mark" data-severity={severity} title={SEVERITY[severity]}>
      {severity === 'ok' ? <Check /> : <Alert />}
      <span className="visually-hidden">{SEVERITY[severity]}: </span>
    </span>
  )
}

function FindingRow({ finding, picked, onPick }: { finding: Finding; picked: boolean; onPick: () => void }) {
  const row = useRef<HTMLLIElement>(null)
  useEffect(() => {
    if (picked) row.current?.scrollIntoView({ block: 'nearest' })
  }, [picked])
  const body = (
    <>
      <Mark severity={finding.severity} />
      <span>{sentence(finding.message)}</span>
    </>
  )
  return (
    <li ref={row} data-picked={picked}>
      {finding.at && finding.severity !== 'ok' ? (
        <button type="button" className="finding" onClick={onPick}>{body}</button>
      ) : (
        <div className="finding">{body}</div>
      )}
    </li>
  )
}

interface ControlProps {
  name: string
  spec: ParamSpec
  value: ParamValue
  onChange: (value: ParamValue) => void
}

function Control({ name, spec, value, onChange }: ControlProps) {
  const label = spec.label || name.replaceAll('_', ' ')
  if (typeof value === 'boolean') {
    return (
      <label className="control switch">
        <span>{label}</span>
        <input type="checkbox" role="switch" checked={value} onChange={(event) => onChange(event.target.checked)} />
      </label>
    )
  }
  return <Slider label={label} spec={spec} value={value} onChange={onChange} />
}

function Slider({ label, spec, value, onChange }: { label: string; spec: ParamSpec; value: number; onChange: (value: number) => void }) {
  const [min, max] = [spec.min ?? 0, spec.max ?? 100]
  const step = spec.step ?? (spec.whole ? 1 : (max - min) / 100 > 0.5 ? 1 : 0.1)
  const [text, setText] = useState(value.toFixed(decimals(step)))
  const sent = useRef(value)
  useEffect(() => {
    sent.current = value
    setText(value.toFixed(decimals(step)))
  }, [value, step])

  // Se construye al soltar, no a cada píxel: cada medida es una pieza de verdad y tarda segundos.
  const commit = () => {
    const typed = Number(text.replace(',', '.'))
    if (text.trim() === '' || Number.isNaN(typed)) return setText(sent.current.toFixed(decimals(step)))
    const inside = Math.min(max, Math.max(min, spec.whole ? Math.round(typed) : typed))
    setText(String(inside))
    if (inside === sent.current) return
    sent.current = inside
    onChange(inside)
  }
  const position = Number(text.replace(',', '.'))
  const filled = ((Math.min(max, Math.max(min, position || min)) - min) / (max - min || 1)) * 100
  return (
    <div className="control">
      <span aria-hidden="true">{label}</span>
      <span className="value">
        <input
          type="text"
          inputMode="decimal"
          aria-label={`${label}${spec.unit ? `, ${spec.unit}` : ''}`}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onBlur={commit}
          onKeyDown={(event) => event.key === 'Enter' && commit()}
        />
        {spec.unit && <span>{spec.unit}</span>}
      </span>
      <input
        type="range"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={position || min}
        style={{ '--filled': `${filled}%` } as React.CSSProperties}
        onChange={(event) => setText(Number(event.target.value).toFixed(decimals(step)))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
      />
    </div>
  )
}
