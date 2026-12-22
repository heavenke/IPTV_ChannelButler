/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        ink: {
          950: '#090e16',
          900: '#0e1621',
          850: '#151e2a',
          800: '#1a2432',
          750: '#202d3c',
          700: '#28384b',
        },
        signal: {
          violet: '#6395ff',
          cyan: '#22d3ee',
          mint: '#34d399',
          amber: '#fbbf24',
          rose: '#fb7185',
        },
        violet: {
          100: '#e0ebff',
          200: '#b9d1ff',
          300: '#93b7ff',
          400: '#74a1ff',
          500: '#5184ef',
        },
      },
      fontFamily: {
        sans: ['Inter Variable', 'PingFang SC', 'Microsoft YaHei', 'Noto Sans CJK SC', 'system-ui', 'sans-serif'],
        display: ['Inter Variable', 'PingFang SC', 'Microsoft YaHei', 'Noto Sans CJK SC', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono Variable', 'JetBrains Mono', 'ui-monospace', 'monospace'],
      },
      boxShadow: {
        glow: '0 0 0 1px rgba(99, 149, 255, 0.12), 0 20px 60px -32px rgba(68, 116, 236, 0.5)',
        panel: '0 1px 0 0 rgba(255,255,255,0.03) inset, 0 24px 80px -40px rgba(0,0,0,0.9)',
      },
      keyframes: {
        'fade-up': {
          '0%': { opacity: '0', transform: 'translateY(10px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        'pulse-soft': {
          '0%, 100%': { opacity: '0.55' },
          '50%': { opacity: '1' },
        },
        'scan': {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(300%)' },
        },
      },
      animation: {
        'fade-up': 'fade-up 500ms ease-out both',
        'pulse-soft': 'pulse-soft 2.4s ease-in-out infinite',
        'scan': 'scan 2.2s linear infinite',
      },
    },
  },
  plugins: [],
}
