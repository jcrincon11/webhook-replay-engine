/** @type {import('tailwindcss').Config} */
const c = (name) => `var(--color-${name})`
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      // Los valores viven en src/tokens.css. Ámbar: lo que hace una persona. Azul: lo que mide el sistema.
      colors: {
        paper: c('paper'), panel: c('paper-2'), deep: c('paper-3'), ink: c('ink'), 'ink-2': c('ink-2'), muted: c('muted'),
        rule: c('rule'), 'rule-2': c('rule-2'), person: c('accent'), 'person-ink': c('accent-ink'), 'person-soft': c('accent-soft'),
        cool: c('cool'), 'cool-soft': c('cool-soft'), ok: c('ok'), 'ok-soft': c('ok-soft'), bad: c('bad'), 'bad-soft': c('bad-soft'),
      },
      fontFamily: { sans: 'var(--font-body)', mono: 'var(--font-outlier)' },
      borderRadius: { card: 'var(--radius-card)', ctl: 'var(--radius-pill)' },
    },
  },
}
