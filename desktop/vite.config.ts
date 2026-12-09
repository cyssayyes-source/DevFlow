import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
  base: './',
  plugins: [react()],
  optimizeDeps: { include: ['react-markdown', 'remark-gfm', 'highlight.js/lib/core',
    'highlight.js/lib/languages/python', 'highlight.js/lib/languages/javascript', 'highlight.js/lib/languages/typescript',
    'highlight.js/lib/languages/json', 'highlight.js/lib/languages/bash', 'highlight.js/lib/languages/css', 'highlight.js/lib/languages/xml'] },
  // Electron also emits into dist; rebuilding the renderer must preserve it.
  build: { emptyOutDir: false },
});
