import type { Config } from 'tailwindcss';
import plugin from 'tailwindcss/plugin';
import { BREAKPOINTS, MEDIA } from './src/lib/breakpoints';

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
        sans: ['var(--font-inter)', 'system-ui', 'sans-serif'],
        mono: ['var(--font-mono)', 'monospace'],
      },
      // Two steps below text-xs, so sub-12px type is a decision made once here
      // rather than re-invented as text-[10px]/text-[11px] at each call site.
      // caption: page-level fine print (terms, attribution, footers).
      // micro: dense chrome and any line that must survive a 360px viewport.
      fontSize: {
        caption: ['0.6875rem', { lineHeight: '0.9375rem' }],
        micro: ['0.625rem', { lineHeight: '0.875rem' }],
      },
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
