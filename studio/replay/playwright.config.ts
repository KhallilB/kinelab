import {defineConfig} from '@playwright/test'
const url = 'http://127.0.0.1:4189'
export default defineConfig({
  testMatch: '**/*.check.ts',
  webServer: {command:'../../.venv/bin/python -m http.server 4189 --bind 127.0.0.1 --directory dist',url},
  use:{baseURL:url,launchOptions:{args:['--enable-unsafe-swiftshader']}}
})
