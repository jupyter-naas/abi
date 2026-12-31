import type { Config } from 'tailwindcss';
import plugin from 'tailwindcss/plugin';
import { BREAKPOINTS, MEDIA } from './src/lib/breakpoints';
import { TYPE_SCALE } from './src/lib/type-scale';

const config: Config = {
  darkMode: ['class'],
  content: [
    './src/pages/**/*.{js,ts,jsx,tsx,mdx}',
    './src/components/**/*.{js,ts,jsx,tsx,mdx}',
    './src/app/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    extend: {
      // The shared breakpoints (src/lib/breakpoints.ts): phone is `max-md:`, tablet `md:max-lg:`,
      // desktop `lg:`. Same values as Tailwind's defaults, so sm, xl and 2xl stay as they are.
      screens: {
        md: `${BREAKPOINTS.tablet}px`,
        lg: `${BREAKPOINTS.desktop}px`,
      },
      colors: {
        border: 'hsl(var(--border))',
        input: 'hsl(var(--input))',
        ring: 'hsl(var(--ring))',
        background: 'hsl(var(--background))',
        foreground: 'hsl(var(--foreground))',
        primary: {
          DEFAULT: 'hsl(var(--primary))',
          foreground: 'hsl(var(--primary-foreground))',
        },
        secondary: {
          DEFAULT: 'hsl(var(--secondary))',
          foreground: 'hsl(var(--secondary-foreground))',
        },
        destructive: {
          DEFAULT: 'hsl(var(--destructive))',
          foreground: 'hsl(var(--destructive-foreground))',
        },
        muted: {
          DEFAULT: 'hsl(var(--muted))',
          foreground: 'hsl(var(--muted-foreground))',
        },
        accent: {
          DEFAULT: 'hsl(var(--accent))',
          foreground: 'hsl(var(--accent-foreground))',
        },
        popover: {
          DEFAULT: 'hsl(var(--popover))',
          foreground: 'hsl(var(--popover-foreground))',
        },
        card: {
          DEFAULT: 'hsl(var(--card))',
          foreground: 'hsl(var(--card-foreground))',
        },
        // The state of a piece of work (`ui/state-sign`)
        state: {
          need: 'var(--state-need)',
          'need-surface': 'var(--state-need-surface)',
          run: 'var(--state-run)',
          fail: 'var(--state-fail)',
          'fail-surface': 'var(--state-fail-surface)',
          done: 'var(--state-done)',
        },
        // naas.ai brand colors
        naas: {
          bg: '#19191C',
          fg: '#FAFAFA',
          primary: '#34D399',
          secondary: '#1FA574',
        },
        emerald: {
          50: '#ecfdf5',
          100: '#d1fae5',
          200: '#a7f3d0',
          300: '#6ee7b7',
          400: '#34d399',
          500: '#10b981',
          600: '#059669',
          700: '#047857',
          800: '#065f46',
          900: '#064e3b',
          950: '#022c22',
        },
      },
      fontFamily: {
        // Arabic first, limited to the Arabic letters by its unicode-range (app/layout.tsx): the
        // rest stays in Inter.
        sans: ['var(--font-arabic)', 'var(--font-inter)', 'system-ui', 'sans-serif'],
        mono: ['var(--font-mono)', 'monospace'],
      },
      // Below text-xs: src/lib/type-scale.ts, which cn() reads too.
      fontSize: TYPE_SCALE,
    },
  },
  plugins: [
    plugin(({ addVariant }) => {
      // `coarse:` applies on a touch screen, at any width (40 px targets, 16 px fields).
      addVariant('coarse', `@media ${MEDIA.coarse}`);
      // `phone:` applies where the mobile shell does (`useIsMobile`): below 768 px, or a
      // phone held sideways.
      addVariant('phone', `@media ${MEDIA.mobile}`);
    }),
  ],
};

export default config;
