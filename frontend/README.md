# frontend

Michael Design base: Vite + React 19 + TypeScript + Tailwind v4 + shadcn/ui.

```bash
npm install
npm run dev      # http://localhost:5273
```

- **Tokens**: `src/index.css` (`:root` light, `.dark` dark, mapped in `@theme inline`). Change colours there only.
- **Components**: official shadcn/ui in `src/components/ui/`; `components.json` is configured — add more with `npx shadcn@latest add <name> -y`, answer no to overwrites, never run `shadcn init`.
- **Fonts**: the system stack (`--font-*` in `src/index.css`), not a choice for this product. Install the product's own faces with fontsource and import them in `src/main.tsx`.
