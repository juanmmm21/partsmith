import { type RefObject, useEffect, useRef, useState } from 'react'
import type { Vec3 } from './types.ts'
import type { Project, Viewer } from './viewer.ts'

export type ViewerState = 'starting' | 'ready' | 'flat'

/** Monta la mesa sobre un lienzo. `flat` es que no hay 3D y hay que enseñar la imagen. */
export function useViewer(
  canvas: RefObject<HTMLCanvasElement | null>,
  [width, depth, height]: Vec3,
  onDraw?: (project: Project) => void,
) {
  const viewer = useRef<Viewer | null>(null)
  const drawn = useRef(onDraw)
  drawn.current = onDraw
  const [state, setState] = useState<ViewerState>('starting')

  useEffect(() => {
    let alive = true
    import('./viewer.ts')
      .then(({ Viewer }) => {
        if (!alive || !canvas.current) return
        viewer.current = new Viewer(canvas.current, [width, depth, height], (project) => drawn.current?.(project))
        setState('ready')
      })
      // Sin WebGL no hay mesa que girar, pero hay una imagen de lo mismo.
      .catch(() => alive && setState('flat'))
    return () => {
      alive = false
      viewer.current?.dispose()
      viewer.current = null
    }
  }, [canvas, width, depth, height])

  return { viewer, state, giveUp: () => setState('flat') }
}
