/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/landing.html"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "system-ui", "-apple-system", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "monospace"],
      },
      colors: {
        obsidian: "#050507",
        surface: "#0C0D10",
        card: "#111318",
        borderDark: "#1E222B",
        mint: "#00E599",
        mintSoft: "#A3F7D6",
        coral: "#F24E5E",
      },
    },
  },
  plugins: [],
};
