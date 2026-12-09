import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

export default defineConfig({
  base: '/static/user-research/',
  build: {
    outDir: fileURLToPath(new URL('../../../static/user-research/', import.meta.url)),
    emptyOutDir: false,
    manifest: true,
    sourcemap: false,
    rolldownOptions: {
      input: fileURLToPath(new URL('./src/main.tsx', import.meta.url)),
      onwarn(warning, warn) {
        // This is a client-only entry; React server-component boundaries do not apply.
        if (warning.code === 'MODULE_LEVEL_DIRECTIVE' && warning.message.includes('use client')) return;
        warn(warning);
      },
    },
  },
});
