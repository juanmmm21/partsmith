import { useEffect, useRef, useState } from 'react'
import { fileUrl } from '../api.ts'
import { number, size, verdict } from '../format.ts'
import type { Part, Vec3 } from '../types.ts'
import type { Dimension, Project, Viewer } from '../viewer.ts'
import { Frame } from './icons.tsx'

interface Props {
  part: Part | null
  bed: Vec3
  busy: boolean
  focus: { at: Vec3; turn: number } | null
  onPick: (index: number) => void
}

/** La cifra arriba y la pieza en su cama. Las cotas y los fallos van clavados sobre el dibujo. */
export function Stage({ part, bed, busy, focus, onPick }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const overlay = useRef<HTMLDivElement>(null)
  const viewer = useRef<Viewer | null>(null)
  const shown = useRef<string | null>(null)
  const [state, setState] = useState<'starting' | 'ready' | 'flat'>('starting')
  const [dimensions, setDimensions] = useState<Dimension[]>([])
  const [width, depth, height] = bed

  useEffect(() => {
    let alive = true
    const place = (project: Project) => {
      for (const element of overlay.current?.querySelectorAll<HTMLElement>('[data-at]') ?? []) {
        const at = project(JSON.parse(element.dataset.at ?? '[0,0,0]') as Vec3)
        element.style.visibility = at ? 'visible' : 'hidden'
        if (at) element.style.translate = `${at.x}px ${at.y}px`
      }
    }
    import('../viewer.ts')
      .then(({ Viewer }) => {
        if (!alive || !canvas.current) return
        viewer.current = new Viewer(canvas.current, [width, depth, height], place)
        setState('ready')
      })
      // Sin WebGL no hay mesa que girar, pero la pieza se ve igual en su imagen.
      .catch(() => alive && setState('flat'))
    return () => {
      alive = false
      viewer.current?.dispose()
      viewer.current = null
      shown.current = null
    }
  }, [width, depth, height])

  useEffect(() => {
    if (state !== 'ready' || !part || !viewer.current) return
    const current = viewer.current
    let alive = true
    const reframe = shown.current !== part.design
    current
      .show(fileUrl(part.id, 'stl'), reframe)
      .then(() => {
        if (!alive) return
        shown.current = part.design
        setDimensions(current.dimensions())
      })
      .catch(() => alive && setState('flat'))
    return () => {
      alive = false
    }
  }, [part, state])

  useEffect(() => {
    if (focus) viewer.current?.lookAt(focus.at)
  }, [focus])

  const pins = part?.report.findings.flatMap((finding, index) =>
    finding.at && finding.severity !== 'ok' && finding.severity !== 'note'
      ? [{ ...finding, at: finding.at, index }]
      : [],
  )

  return (
    <section className="stage" aria-label="Part" aria-busy={busy}>
      {part && (
        <header className="figure">
          <h1>{part.title}</h1>
          <p className="measure">
            {size(part.report.size)}
            <span> mm</span>
          </p>
          <p className="gist">
            {verdict(part.report)}
          </p>
        </header>
      )}
      <div className="bed" data-busy={busy}>
        {state === 'flat' ? (
          part && <img src={fileUrl(part.id, 'png')} alt={`Preview of ${part.title}`} />
        ) : (
          <canvas
            ref={canvas}
            role="img"
            aria-label={part ? `${part.title}, 3D view you can turn` : 'Empty print bed'}
          />
        )}
        {part && state === 'ready' && (
          <div className="overlay" ref={overlay}>
            {dimensions.map(({ axis, at }) => (
              <span key={axis} className="dimension" data-at={JSON.stringify(at)}>
                <span>{number(part.report.size[axis])}</span>
              </span>
            ))}
            {pins?.map((pin) => (
              <button
                key={pin.index}
                type="button"
                className="pin"
                data-at={JSON.stringify(pin.at)}
                data-severity={pin.severity}
                aria-label={pin.message}
                onClick={() => onPick(pin.index)}
              />
            ))}
          </div>
        )}
        {part && state === 'ready' && (
          <button
            type="button"
            className="icon-button reframe"
            aria-label="Center the part"
            onClick={() => viewer.current?.frameAll()}
          >
            <Frame />
          </button>
        )}
      </div>
    </section>
  )
}
