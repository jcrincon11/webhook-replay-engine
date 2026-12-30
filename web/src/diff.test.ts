import { describe, expect, it } from 'vitest'
import { diffLines, pretty } from './diff'

describe('diffLines', () => {
  it('marca solo la línea que cambió', () => {
    expect(diffLines('{\n  "a": 1,\n  "b": 2\n}', '{\n  "a": 9,\n  "b": 2\n}')).toEqual([
      { kind: 'same', text: '{' },
      { kind: 'del', text: '  "a": 1,' },
      { kind: 'add', text: '  "a": 9,' },
      { kind: 'same', text: '  "b": 2' },
      { kind: 'same', text: '}' },
    ])
  })
  it('detecta líneas insertadas y borradas sin arrastrar el resto', () => {
    expect(diffLines('a\nb\nc', 'a\nx\nb').map((l) => l.kind + l.text)).toEqual(['samea', 'addx', 'sameb', 'delc'])
  })
  it('no bloquea el navegador con textos enormes', () => {
    const big = Array.from({ length: 20000 }, (_, i) => `l${i}`).join('\n')
    expect(diffLines(big, big + '\nz').filter((l) => l.kind !== 'same')).toEqual([{ kind: 'add', text: 'z' }])
    expect(diffLines(big, big.replace(/l/g, 'm')).length).toBe(40000)
  })
})

describe('pretty', () => {
  it('no altera números que JavaScript no puede representar', () => {
    expect(pretty('{"id":12345678901234567890}')).toBe('{"id":12345678901234567890}')
    expect(pretty('{"a":1.10}')).toBe('{"a":1.10}')
  })
  it('da formato cuando es seguro y deja intacto lo inválido', () => {
    expect(pretty('{"a": 1}')).toBe('{\n  "a": 1\n}')
    expect(pretty('{mal')).toBe('{mal')
  })
  it('respeta claves repetidas', () => {
    expect(pretty('{"a":1,"a":2}')).toBe('{"a":1,"a":2}')
  })
})
