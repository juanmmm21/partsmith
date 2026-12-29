import { useEffect, useState } from 'react'
import { Parts } from './Parts.tsx'
import { Projects } from './Projects.tsx'
import { readRoute } from './route.ts'

export function App() {
  const [route, setRoute] = useState(() => readRoute(location.hash))
  const [visited, setVisited] = useState(route.section === 'parts')

  useEffect(() => {
    const follow = () => setRoute(readRoute(location.hash))
    addEventListener('hashchange', follow)
    return () => removeEventListener('hashchange', follow)
  }, [])
  useEffect(() => {
    if (route.section === 'parts') setVisited(true)
  }, [route.section])

  const parts = route.section === 'parts'
  return (
    <>
      {/* Las piezas se quedan montadas al ir a los proyectos: un diseño a medias no se pierde. */}
      {(visited || parts) && <Parts active={parts} />}
      {route.section === 'projects' && <Projects project={route.project} version={route.version} />}
    </>
  )
}
