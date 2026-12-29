import { type MouseEvent, useEffect, useRef } from 'react'
import { litWires } from '../project.ts'
import type { Wiring } from '../types.ts'
import type { Highlight } from './ProjectStage.tsx'

interface Props {
  title: string
  wiring: Wiring
  highlight: Highlight
  onPick: (name: string | null) => void
}

/** El esquema que dibuja el servidor. Aquí solo se enciende lo señalado y se escucha dónde se toca. */
export function WiringSheet({ title, wiring, highlight, onPick }: Props) {
  const sheet = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const root = sheet.current
    if (!root) return
    const wires = litWires(highlight.names, wiring.wires)
    const units = new Set(highlight.names)
    for (const part of root.querySelectorAll<SVGElement>('[data-wire], [data-unit]')) {
      const { wire, unit } = part.dataset
      const lit = wire !== undefined ? wires.has(wire) : unit !== undefined && units.has(unit)
      part.toggleAttribute('data-lit', lit)
    }
    // Un cable puede ser más ancho que la vista: lo que se lleva a ella es su número.
    const first = root.querySelector('.number[data-lit]') ?? root.querySelector('[data-lit]')
    root.toggleAttribute('data-picking', first !== null)
    root.dataset.tone = highlight.tone
    if (first) reveal(root, first)
  }, [wiring, highlight])

  const pick = (event: MouseEvent) => {
    const part = (event.target as Element).closest<SVGElement>('[data-wire], [data-unit]')
    onPick(part?.dataset.wire ?? part?.dataset.unit ?? null)
  }

  return (
    // Con teclado y lector de pantalla se usa la lista de cables, que dice lo mismo.
    <div
      ref={sheet}
      className="sheet"
      role="group"
      tabIndex={0}
      aria-label={`Wiring of ${title}`}
      style={{ '--natural': `${wiring.width}px` } as React.CSSProperties}
      onClick={pick}
      // El servidor escapa todos los nombres, y la política de la página no deja correr nada escrito aquí.
      dangerouslySetInnerHTML={{ __html: wiring.svg }}
    />
  )
}

/** Mueve solo el esquema: `scrollIntoView` arrastraría también la página en el móvil. */
function reveal(root: HTMLElement, part: Element) {
  const frame = root.getBoundingClientRect()
  const box = part.getBoundingClientRect()
  const outside = box.left < frame.left || box.right > frame.right || box.top < frame.top || box.bottom > frame.bottom
  if (!outside) return
  root.scrollBy({
    left: box.left + box.width / 2 - frame.left - frame.width / 2,
    top: box.top + box.height / 2 - frame.top - frame.height / 2,
    behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
  })
}
