export type Route =
  | { section: 'parts'; part: string | null }
  /** Sin `version`, la última: el enlace sigue valiendo cuando el proyecto cambia. */
  | { section: 'projects'; project: string | null; version: number | null }

export function readRoute(hash: string): Route {
  const project = /^#\/project\/([0-9a-f]{12})(?:\/([1-9]\d{0,5}))?$/.exec(hash)
  if (project?.[1]) {
    return { section: 'projects', project: project[1], version: project[2] ? Number(project[2]) : null }
  }
  if (hash === '#/projects') return { section: 'projects', project: null, version: null }
  return { section: 'parts', part: /^#\/part\/([0-9a-f]{12})$/.exec(hash)?.[1] ?? null }
}

export const projectLink = (id: string, version: number | null = null) =>
  `#/project/${id}${version === null ? '' : `/${version}`}`
