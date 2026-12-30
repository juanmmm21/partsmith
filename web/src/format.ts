import type { Component, ComponentKind, Part, Report, Vec3 } from './types.ts'

export const number = (value: number) => String(Math.round(value * 100) / 100)

export const size = (value: Vec3) => value.map(number).join(' × ')

/** Lo que alguien quiere saber antes de imprimir, en una línea. */
export function verdict(report: Report): string {
  const errors = report.findings.filter((finding) => finding.severity === 'error').length
  if (errors > 0) return errors === 1 ? 'One thing to fix' : `${errors} things to fix`
  const how = report.needs_supports ? 'Prints with supports' : 'Prints without supports'
  return `${how}, about ${number(report.filament_g)} g of PLA`
}

/** Decimales con los que se enseña un mando: los de su paso. */
export function decimals(step: number): number {
  const text = String(step)
  return text.includes('.') ? text.length - text.indexOf('.') - 1 : 0
}

/** Una entrada por diseño: la medida nueva de una pieza ocupa el sitio de la anterior. */
export function shelve(parts: Part[], fresh: Part): Part[] {
  return [fresh, ...parts.filter((part) => part.design !== fresh.design)]
}

const GROUPS: [string, ComponentKind[]][] = [
  ['Boards', ['board']],
  ['Motors', ['servo', 'motor']],
  ['Sensors and cameras', ['sensor', 'camera']],
  ['Screens', ['display']],
  ['Drivers and power', ['driver', 'supply']],
  ['Other', ['other']],
]

/** Los componentes por grupos, en el orden del catálogo y sin grupos vacíos. */
export function grouped(components: Component[]): { title: string; items: Component[] }[] {
  return GROUPS.map(([title, kinds]) => ({
    title,
    items: components.filter((component) => kinds.includes(component.kind)),
  })).filter((group) => group.items.length > 0)
}
