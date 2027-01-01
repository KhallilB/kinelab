import { defineConfig } from '@playwright/test'
const url='http://127.0.0.1:8017'
export default defineConfig({
  testMatch:'**/*.check.ts',
  webServer:{command:'../node_modules/.bin/vite build && ../../.venv/bin/python ../../examples/identify.py',url},
  use:{baseURL:url,reducedMotion:'reduce',launchOptions:{args:['--enable-unsafe-swiftshader']}}
})
