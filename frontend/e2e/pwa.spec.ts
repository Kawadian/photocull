import { expect, test } from '@playwright/test'

test('serves an installable photo browser with correctly sized home screen icons', async ({ page }) => {
  await page.goto('/')
  const manifestLink = page.locator('link[rel="manifest"]')
  await expect(manifestLink).toHaveCount(1)
  const response = await page.request.get((await manifestLink.getAttribute('href'))!)
  const manifest = await response.json()
  expect(manifest).toMatchObject({ name: 'Photocull', start_url: '/?view=browser', display: 'standalone' })
  for (const size of [192, 512]) {
    const icon = manifest.icons.find((item: { sizes: string }) => item.sizes === `${size}x${size}`)
    const image = await page.request.get(new URL(icon.src, response.url()).href)
    expect(image.ok()).toBeTruthy()
    const data = await image.body()
    expect([data.readUInt32BE(16), data.readUInt32BE(20)]).toEqual([size, size])
  }
  expect(manifest.icons.some((item: { purpose?: string }) => item.purpose === 'maskable')).toBeTruthy()
  const appleIcon = await page.locator('link[rel="apple-touch-icon"]').getAttribute('href')
  expect((await (await page.request.get(appleIcon!)).body()).readUInt32BE(16)).toBe(180)
})

test('opens an offline notice from the installed app start URL', async ({ page, context }) => {
  await page.goto('/?view=browser')
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => true))
  // A worker takes control on the next navigation after installation.
  await page.reload()
  await expect.poll(() => page.evaluate(() => !!navigator.serviceWorker.controller)).toBeTruthy()
  await context.setOffline(true)
  await page.reload()
  await expect(page.getByText('サーバーに接続できません。接続を確認して再読み込みしてください。')).toBeVisible()
})
