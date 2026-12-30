export type Line = { kind: 'same' | 'add' | 'del'; text: string }

const MAX_CELLS = 1_000_000

export function diffLines(before: string, after: string): Line[] {
  const a = before.split('\n')
  const b = after.split('\n')
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start++
  let endA = a.length
  let endB = b.length
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA--; endB-- }

  const line = (kind: Line['kind']) => (text: string): Line => ({ kind, text })
  const midA = a.slice(start, endA)
  const midB = b.slice(start, endB)
  return [
    ...a.slice(0, start).map(line('same')),
    // Con cambios gigantes se muestra el bloque completo en vez de congelar la página.
    ...(midA.length * midB.length > MAX_CELLS ? [...midA.map(line('del')), ...midB.map(line('add'))] : lcs(midA, midB)),
    ...a.slice(endA).map(line('same')),
  ]
}

function lcs(a: string[], b: string[]): Line[] {
  const t = Array.from({ length: a.length + 1 }, () => new Uint32Array(b.length + 1))
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      t[i][j] = a[i] === b[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1])
  const out: Line[] = []
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) { out.push({ kind: 'same', text: a[i++] }); j++ }
    else if (i < a.length && (j >= b.length || t[i + 1][j] >= t[i][j + 1])) out.push({ kind: 'del', text: a[i++] })
    else out.push({ kind: 'add', text: b[j++] })
  }
  return out
}

const compact = (s: string) => s.replace(/"(?:[^"\\]|\\.)*"|\s+/g, (m) => (m[0] === '"' ? m : ''))

/** Da formato al JSON solo si no cambia ningún valor (enteros grandes, 1.10, claves repetidas). */
export function pretty(raw: string): string {
  try {
    const value = JSON.parse(raw)
    return JSON.stringify(value) === compact(raw) ? JSON.stringify(value, null, 2) : raw
  } catch {
    return raw
  }
}
