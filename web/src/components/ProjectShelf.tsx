import { drawingUrl } from '../api.ts'
import { when } from '../project.ts'
import { projectLink } from '../route.ts'
import type { ProjectLine } from '../types.ts'

export function ProjectShelf({ projects, current }: { projects: ProjectLine[]; current: string | null }) {
  return (
    <nav className="shelf" aria-label="Projects">
      <section>
        <h2>Your projects</h2>
        <ul className="parts">
          {projects.map((project) => (
            <li key={project.id}>
              <a
                className="card"
                href={projectLink(project.id)}
                aria-current={project.id === current ? 'page' : undefined}
              >
                <span className="thumb">
                  {project.drawable && (
                    <img src={drawingUrl(project.id, project.version)} alt="" loading="lazy" width="56" height="42" />
                  )}
                </span>
                <span className="text">
                  <strong>{project.title}</strong>
                  <small>{when(project.updated)}</small>
                </span>
              </a>
            </li>
          ))}
        </ul>
      </section>
    </nav>
  )
}
