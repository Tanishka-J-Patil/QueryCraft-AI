/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        brand: {
          bg: "#F8FCFF",
          card: "#EAF4FB",
          border: "#C9DFEF",
          text: "#263746",
          muted: "#263746",
          accent: "#003049",
          accentTint: "#DCECF7",
          success: "#16A34A",
          error: "#DC2626",
          warning: "#D97706",
          dark: "#003049",
        },
        blue: {
          50: "#DCECF7",
          100: "#EAF4FB",
          200: "#C9DFEF",
          300: "#263746",
          400: "#003049",
          500: "#003049",
          600: "#003049",
          700: "#263746",
          800: "#003049",
          900: "#003049",
        },
      },
      fontFamily: {
        sans: ["Inter", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "Roboto", "sans-serif"],
        mono: ["JetBrains Mono", "Fira Code", "Courier New", "monospace"],
      },
    },
  },
  plugins: [],
};
