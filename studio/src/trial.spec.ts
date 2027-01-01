import { expect, test, type Page } from '@playwright/test'

const next = { token: 'hidden-token', left: 'hidden-A', right: 'hidden-B' }
const frames = Array.from({ length: 60 }, (_, i) => [
  [0,.9,0], [0,1.4,0], [0,1.65,0],
  ...[-.2,.2].flatMap(x => [[x,1.4,0],[x,1.25,.25],[x,1+i/60,.45]]),
  ...[-.16,.16].flatMap(x => [[x,.9,0],[x,.5,.1],[x,.08,0]]),
])
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

test.beforeEach(async ({ page }) => {
  await page.route('**/resume', route => route.fulfill({ json: { status:'ready', saved_count:0, next } }))
  await page.route('**/stimulus', route => route.fulfill({ json: { fps:30, left:frames, right:frames } }))
})

test('both views share a clock, step and orbit at large type', async ({ page }) => {
  await page.goto('/')
  await expect(button(page,'Play')).toBeFocused()
  await button(page,'Play').press('Enter')
  await expect(page.getByRole('slider')).not.toHaveValue('0')
  await button(page,'Pause').press('Space')
  await button(page,'Reach at 1 s').click()
  const labels = page.locator('.frames span')
  await expect(labels).toHaveText(['Left · Frame 30','Right · Frame 30'])
  const before = await page.locator('canvas').screenshot()
  await button(page,'Turn right').press('Enter')
  expect(await page.locator('canvas').screenshot()).not.toEqual(before)
  await page.setViewportSize({width:320,height:700})
  await page.evaluate(() => document.documentElement.style.fontSize='200%')
  await button(page,'Previous frame').click()
  await expect(labels).toHaveText(['Left · Frame 29','Right · Frame 29'])
  await page.getByRole('slider').press('ArrowRight')
  await expect(labels).toHaveText(['Left · Frame 30','Right · Frame 30'])
  expect(await page.evaluate(() => document.body.scrollWidth)).toBe(320)
})

async function practice(page: Page) {
  await page.goto('/')
  await page.getByLabel('Left',{exact:true}).press('Space')
  await page.keyboard.press('Tab')
  await expect(button(page,'Finish practice')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(button(page,'Play')).toBeFocused()
  expect(await page.content()).not.toContain('hidden-')
  await expect(button(page,'Save choice')).toBeDisabled()
  await page.getByLabel('Right',{exact:true}).press('Space')
  await button(page,'Save choice').press('Enter')
}

test('practice stays local and scoring waits for a matching receipt', async ({page}) => {
  const votes: unknown[] = []
  const { promise, resolve } = Promise.withResolvers<void>()
  await page.route('**/ratings', async route => {
    votes.push(route.request().postDataJSON())
    await promise
    await route.fulfill({json:{status:'saved', token:next.token, choice:'right', saved_count:1, next:null}})
  })
  await practice(page)
  await expect(page.getByRole('status')).toContainText('Saving')
  expect(votes).toEqual([{ token:next.token, choice:'right' }])
  resolve()
  await expect(page.getByRole('status')).toContainText('1 saved')
})

for (const committed of [true,false]) {
  test('resume after uncertain vote, committed = ' + committed, async ({page}) => {
    await page.route('**/ratings', route => committed ? route.abort() :
      route.fulfill({json:{status:'saved', token:'wrong', choice:'right', saved_count:1, next:null}}))
    await practice(page)
    await expect(button(page,'Check progress')).toBeFocused()
    await expect(page.getByRole('status')).not.toContainText('saved')
    if (committed) {
      await page.route('**/resume', route => route.fulfill({json:{status:'ready',saved_count:1,next:null}}))
      await page.reload()
      await expect(page.getByRole('status')).toContainText('1 saved')
    } else {
      await page.keyboard.press('Enter')
      await expect(button(page,'Save choice')).toBeDisabled()
      await expect(button(page,'Play')).toBeFocused()
    }
  })
}

test('only the acknowledged vote is shown and the next pair starts blank', async ({ page }) => {
  const second = { ...next, token:'hidden-next' }
  let votes = 0
  await page.route('**/ratings', async route => {
    votes++
    await page.route('**/resume', route => route.fulfill({ json: { status:'ready', saved_count:1, next:second } }))
    await route.fulfill({json:{status:'saved', token:next.token, choice:'right', saved_count:1, next:second}})
  })
  await practice(page)
  await expect(page.getByRole('status')).toHaveText('1 saved. You chose Right.')
  await expect(button(page,'Next pair')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('status')).toHaveText('Pair 2 · 1 saved')
  await expect(button(page,'Save choice')).toBeDisabled()
  await page.reload()
  await expect(page.getByRole('status')).toHaveText('Pair 2 · 1 saved')
  expect(votes).toBe(1)
})

for (const action of ['take a break', 'lose graphics']) {
  test(action + ' leaves the pair unanswered', async ({page}) => {
    const shown: string[] = []
    let votes = 0
    await page.route('**/resume', route => route.fulfill({json:{status:'ready', saved_count:1, next}}))
    await page.route('**/ratings', route => { votes++; return route.abort() })
    page.on('request', request => {
      if (request.url().endsWith('/stimulus')) shown.push(request.postDataJSON().token)
    })
    await page.goto('/')
    await button(page,'Play').click()
    await page.getByLabel('Right',{exact:true}).press('Space')
    await expect(button(page,'Save choice')).toBeEnabled()
    if (action === 'take a break') {
      const skip = button(page,'Skip and take a break')
      await expect(skip).toBeVisible()
      await skip.press('Enter')
      await expect(button(page,'Resume')).toBeFocused()
      await expect(page.getByRole('status')).toContainText('unanswered')
      await expect(page.locator('canvas')).toHaveCount(0)
      await page.keyboard.press('Enter')
    } else {
      await page.locator('canvas').evaluate((canvas: HTMLCanvasElement) => {
        canvas.getContext('webgl2')!.getExtension('WEBGL_lose_context')!.loseContext()
      })
      await expect(button(page,'Reload')).toBeFocused()
      await expect(button(page,'Save choice')).toHaveCount(0)
      await page.keyboard.press('Enter')
    }
    await expect(button(page,'Play')).toBeFocused()
    await expect(page.locator(':checked')).toHaveCount(0)
    await expect(button(page,'Save choice')).toBeDisabled()
    expect(shown).toEqual([next.token,next.token])
    expect(votes).toBe(0)
  })
}

test('both views stay visible with keyboard controls at 400% zoom', async ({page}) => {
  await page.setViewportSize({width:320,height:180})
  await page.goto('/')
  await page.getByLabel('Left',{exact:true}).press('Space')
  await button(page,'Finish practice').press('Enter')
  await expect(button(page,'Play')).toBeFocused()
  for (const name of ['Play','Previous frame','Next frame','Reach at 1 s','Turn left','Turn right']) {
    if (name !== 'Play') await page.keyboard.press('Tab')
    await expect(button(page,name)).toBeFocused()
    await expect(button(page,name)).toBeInViewport({ratio:1})
    await expect(page.locator('canvas')).toBeInViewport({ratio:1})
    const canvas = await page.locator('canvas').boundingBox()
    expect((await button(page,name).boundingBox())!.y).toBeGreaterThanOrEqual(canvas!.y+canvas!.height)
  }
})

test('a practice break stops playback and sends no choice', async ({page}) => {
  const votes:string[] = []
  page.on('request',request => { if(request.url().endsWith('/ratings')) votes.push(request.url()) })
  await page.goto('/')
  await expect(button(page,'Play')).toBeFocused()
  await button(page,'Play').press('Enter')
  await expect(page.getByRole('slider')).not.toHaveValue('0')
  await button(page,'Pause').press('Space')
  await page.getByLabel('Left',{exact:true}).press('Space')
  await button(page,'Take a break').press('Enter',{timeout:2000})
  await expect(button(page,'Resume')).toBeFocused()
  await expect(page.getByRole('status')).toContainText('withdraw')
  await expect(page.locator('canvas')).toHaveCount(0)
  await page.keyboard.press('Enter')
  await expect(button(page,'Play')).toBeFocused()
  await expect(page.getByRole('slider')).toHaveValue('0')
  await expect(button(page,'Finish practice')).toBeDisabled()
  await page.close()
  expect(votes).toEqual([])
})
