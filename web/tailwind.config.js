/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        ground: '#e9edf1', panel: '#ffffff', ink: '#14202b', soft: '#51606e', line: '#d3dae1',
        post: '#2340c7', ok: '#0f6e43', wait: '#8a5200', dead: '#b0231b',
      },
      fontFamily: {
        sans: ['"Schibsted Grotesk Variable"', 'system-ui', 'sans-serif'],
        mono: ['"IBM Plex Mono"', 'ui-monospace', 'monospace'],
      },
    },
  },
}
