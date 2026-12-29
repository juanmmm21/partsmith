import { stepUrl } from '../api.ts'
import { named } from '../project.ts'
import type { Manual, ManualStep, ProjectDetail } from '../types.ts'

/** El montaje, de arriba abajo: primero los pasos y al final lo que se mide antes de encender. */
export function StepsSheet({ project, manual }: { project: ProjectDetail; manual: Manual }) {
  return (
    <div className="steps" role="region" tabIndex={0} aria-label={`Assembly steps of ${project.title}`}>
      <ol>
        {manual.steps.map((step) => (
          <li key={step.id}>
            <h2>{step.number}. {step.title}</h2>
            {step.drawn && (
              <img
                src={stepUrl(project.id, project.version, step.id)}
                alt={`Drawing of step ${step.number}`}
                width={1200}
                height={900}
                loading="lazy"
              />
            )}
            <p>{step.text}</p>
            <Lines step={step} />
          </li>
        ))}
      </ol>
      {manual.first_checks.length > 0 && (
        <section>
          <h2>Before you plug it in</h2>
          <ol className="tests">
            {manual.first_checks.map((check) => (
              <li key={check.do}>
                {check.do}
                <small>{check.expect}</small>
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  )
}

function Lines({ step }: { step: ManualStep }) {
  const rows = [
    { what: 'Parts', lines: step.places.map(({ kind, title }) => (kind === 'part' ? named(title) : title)) },
    { what: 'Screws', lines: step.screws },
    {
      what: 'Wires',
      lines: step.wires.map(({ number, joins, colour }) => `${number}: ${joins}${colour && `, ${colour}`}`),
    },
    { what: 'Tools', lines: step.tools },
  ].filter(({ lines }) => lines.length > 0)
  return (
    <dl>
      {rows.map(({ what, lines }) => (
        <div key={what}>
          <dt>{what}</dt>
          <dd>{lines.map((line, index) => <span key={index}>{line}</span>)}</dd>
        </div>
      ))}
    </dl>
  )
}
