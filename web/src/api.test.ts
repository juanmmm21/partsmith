import { expect, test } from 'vitest'
import { readLines, sentence } from './api.ts'
import { decimals, grouped, shelve, size, verdict } from './format.ts'
import type { Component, ComponentKind, Finding, Part, Report } from './types.ts'

function stream(...chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk)
      controller.close()
    },
  })
}

test('lines survive being cut anywhere, even inside a letter', async () => {
  const bytes = new TextEncoder().encode('{"a":"ñ"}\n\n{"b":2}')
  for (let cut = 1; cut < bytes.length; cut++) {
    const lines: string[] = []
    for await (const line of readLines(stream(bytes.slice(0, cut), bytes.slice(cut)))) lines.push(line)
    expect(lines).toEqual(['{"a":"ñ"}', '{"b":2}'])
  }
})

test('messages read as sentences', () => {
  expect(sentence('there is no part')).toBe('There is no part.')
  expect(sentence('What for?')).toBe('What for?')
})

const report = (findings: Partial<Finding>[], needs_supports = false) =>
  ({ findings, needs_supports, filament_g: 4.299 }) as Report

test('the verdict puts errors before supports', () => {
  expect(verdict(report([{ severity: 'ok' }]))).toBe('Prints without supports, about 4.3 g of PLA')
  expect(verdict(report([{ severity: 'warning' }], true))).toBe('Prints with supports, about 4.3 g of PLA')
  expect(verdict(report([{ severity: 'error' }], true))).toBe('One thing to fix')
  expect(verdict(report([{ severity: 'error' }, { severity: 'error' }]))).toBe('2 things to fix')
})

test('sizes and steps', () => {
  expect(size([10, 7.4, 20.004])).toBe('10 × 7.4 × 20')
  expect([1, 0.5, 0.25].map(decimals)).toEqual([0, 1, 2])
})

test('a new measurement replaces the design it comes from', () => {
  const part = (id: string, design: string) => ({ id, design }) as Part
  const shelf = [part('1', 'a'), part('2', 'b')]
  expect(shelve(shelf, part('3', 'b')).map((p) => p.id)).toEqual(['3', '1'])
})

test('every kind of component has its group, and empty groups are left out', () => {
  const kinds: Record<ComponentKind, true> = {
    board: true, servo: true, motor: true, camera: true, sensor: true,
    display: true, driver: true, supply: true, other: true,
  }
  const components = (Object.keys(kinds) as ComponentKind[]).map(
    (kind): Component => ({ name: kind, title: kind, kind, size: [1, 1, 1], source: '', approximate: '' }),
  )
  const names = grouped(components).flatMap((group) => group.items.map((item) => item.name))
  expect(names.sort()).toEqual(Object.keys(kinds).sort())
  expect(grouped(components.slice(0, 1)).map((group) => group.title)).toEqual(['Boards'])
})
