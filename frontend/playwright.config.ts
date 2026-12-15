import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir: './e2e',
  forbidOnly: true,
  timeout: 90000,
  workers: 2,
  reporter: [['list'], ['html', { open: 'never' }]],
  projects: [
    {
      name: 'chromium',
      use: {
        browserName: 'chromium',
        viewport: { width: 1440, height: 1050 },
        launchOptions: { executablePath: process.env.CHROME_PATH },
        screenshot: 'only-on-failure',
      },
    },
  ],
})
