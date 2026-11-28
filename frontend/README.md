# Integrated experiment flow

Dataset -> Experiment Setup -> Baseline Results now uses the real backend API.

- Upload stores the backend `datasetId`.
- Setup reads `/api/scenarios` and displays its locked question/type/scope.
- Prepare calls `/api/experiments/prepare`; it does not compute analytics/facts.
- Context binds dataset/snapshot/scenario/question IDs and frozen filters/periods.
- Results calls `/api/summaries/generate` for one selected baseline per click, using the prepared snapshot.
- Each card has Generate/Regenerate/Retry for its own method; there is no batch button. Retrying one
  method preserves other methods' results/run IDs. Buttons are disabled during
  a pending request to prevent duplicate/overlapping generation calls.
- Counts, selected facts, tables and tool traces come from responses, never fixtures.
- Mock mode is explicitly labeled when returned by the backend.
- Dataset/scenario changes invalidate old context/results; refresh restores context
  from BE through saved IDs. Refresh does not silently regenerate paid outputs.
- S05 is disabled pending real-data scope profiling in the approved catalogue.
- Evaluation references and evaluator keys are never sent by this UI.

Run `npm install` then `npm run dev`. `VITE_API_BASE_URL` defaults to
`http://127.0.0.1:8000`. Set it before starting Vite for another backend.
`npm run build` and `npm run lint` validate the frontend.

Optional full-browser smoke test: `node tests/experiment-flow.cjs` starts isolated
BE mock/FE servers on ports 18000/15173. It requires Playwright and Edge (Windows)
or Chromium, and `BACKEND_PYTHON` pointing to an environment with BE requirements.
`PLAYWRIGHT_MODULE_PATH` can point to an existing Playwright installation. It
checks upload, freeze-only setup, shared snapshot, real API counts/traces, refresh,
per-method failures, and invalidation. It never uses the active server or paid LLMs.

API details: `../backend/docs/technical/backend_v2.md`.

---

Original project setup notes follow:

# React + TypeScript + Vite

This template provides a minimal setup to get React working in Vite with HMR and some ESLint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

## React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

## Expanding the ESLint configuration

If you are developing a production application, we recommend updating the configuration to enable type-aware lint rules:

```js
export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      // Other configs...

      // Remove tseslint.configs.recommended and replace with this
      tseslint.configs.recommendedTypeChecked,
      // Alternatively, use this for stricter rules
      tseslint.configs.strictTypeChecked,
      // Optionally, add this for stylistic rules
      tseslint.configs.stylisticTypeChecked,

      // Other configs...
    ],
    languageOptions: {
      parserOptions: {
        project: ['./tsconfig.node.json', './tsconfig.app.json'],
        tsconfigRootDir: import.meta.dirname,
      },
      // other options...
    },
  },
])

```

You can also install [eslint-plugin-react-x](https://npmx.dev/package/eslint-plugin-react-x) and [eslint-plugin-react-dom](https://npmx.dev/package/eslint-plugin-react-dom) for React-specific lint rules:

```js
// eslint.config.js
import reactX from 'eslint-plugin-react-x'
import reactDom from 'eslint-plugin-react-dom'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      // Other configs...
      // Enable lint rules for React
      reactX.configs['recommended-typescript'],
      // Enable lint rules for React DOM
      reactDom.configs.recommended,
    ],
    languageOptions: {
      parserOptions: {
        project: ['./tsconfig.node.json', './tsconfig.app.json'],
        tsconfigRootDir: import.meta.dirname,
      },
      // other options...
    },
  },
])

```
