import { fileUrl } from '../api.ts'
import { size } from '../format.ts'
import type { Part, Template } from '../types.ts'
import { Plus } from './icons.tsx'

interface Props {
  parts: Part[]
  templates: Template[]
  current: string | null
  busy: string | null
  onOpen: (part: Part) => void
  onTemplate: (name: string) => void
}

export function Shelf({ parts, templates, current, busy, onOpen, onTemplate }: Props) {
  return (
    <nav className="shelf" aria-label="Parts">
      {parts.length > 0 && (
        <section>
          <h2>Your parts</h2>
          <ul className="parts">
            {parts.map((part) => (
              <li key={part.design}>
                <button
                  type="button"
                  className="card"
                  aria-current={part.design === current || undefined}
                  onClick={() => onOpen(part)}
                >
                  <span className="thumb">
                    <img src={fileUrl(part.id, 'png')} alt="" loading="lazy" width="56" height="42" />
                  </span>
                  <span className="text">
                    <strong>{part.title}</strong>
                    <small>{size(part.report.size)} mm</small>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section>
        <h2>Ready-made</h2>
        <ul>
          {templates.map((template) => (
            <li key={template.name}>
              <button
                type="button"
                className="card template"
                disabled={busy !== null}
                aria-busy={busy === template.name}
                onClick={() => onTemplate(template.name)}
              >
                <span className="text">
                  <strong>{template.title}</strong>
                  <small>{template.summary}</small>
                </span>
                <Plus />
              </button>
            </li>
          ))}
        </ul>
      </section>
    </nav>
  )
}
