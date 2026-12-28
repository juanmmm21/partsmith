import type { Provider } from './types.ts'

/** Con qué IA se diseña. La clave se queda en este navegador y viaja solo con cada petición. */
export interface Connection {
  provider: string
  model: string
  key: string
  remember: boolean
}

const PLACE = 'partsmith.connection'

export function loadConnection(): Connection | null {
  try {
    const text = sessionStorage.getItem(PLACE) ?? localStorage.getItem(PLACE)
    return text ? (JSON.parse(text) as Connection) : null
  } catch {
    return null
  }
}

/** Sin marcar «recordar», la clave desaparece al cerrar la pestaña. */
export function saveConnection(connection: Connection): void {
  try {
    const [keep, drop] = connection.remember
      ? [localStorage, sessionStorage]
      : [sessionStorage, localStorage]
    keep.setItem(PLACE, JSON.stringify(connection))
    drop.removeItem(PLACE)
  } catch {
    // Con el almacenamiento bloqueado sirve igual, solo que hasta recargar la página.
  }
}

export function isReady(connection: Connection | null, providers: Provider[]): connection is Connection {
  const provider = providers.find((item) => item.name === connection?.provider)
  if (!connection || !provider) return false
  if (provider.needs_key && !connection.key) return false
  return connection.model !== '' || provider.default_model !== ''
}
