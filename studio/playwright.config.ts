import { defineConfig } from '@playwright/test'

const url = 'http://127.0.0.1:4178'
export default defineConfig({
  testDir: './src',
  webServer: { command: 'npm run build && npm exec -- vite preview --host 127.0.0.1 --port 4178 --strictPort', url },
  use: { baseURL: url, reducedMotion: 'reduce', launchOptions: { args: ['--enable-unsafe-swiftshader'] } },
})
