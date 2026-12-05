import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: [{ find: /^three$/, replacement: require.resolve('three/src/Three.js') }] },
  build: {
    target: 'es2022',
    rolldownOptions: { output: { codeSplitting: { groups: [
      { name: 'MapShaders', test: /[\\/]three[\\/]src[\\/]renderers[\\/]shaders[\\/]/ },
    ] } } },
  },
});
