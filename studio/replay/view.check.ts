import {expect,test, type Page} from '@playwright/test'

async function projectedGap(page:Page){
  const picture=await page.locator('canvas').screenshot()
  return page.evaluate(async base64=>{
    const image=new Image()
    image.src='data:image/png;base64,'+base64
    await image.decode()
    const canvas=document.createElement('canvas')
    const w=canvas.width=image.width, h=canvas.height=image.height
    const context=canvas.getContext('2d')!
    context.drawImage(image,0,0)
    const pixels=context.getImageData(0,0,w,h).data
    const sums=[0,0], counts=[0,0]
    for(let i=0;i<pixels.length;i+=4){
      if(pixels[i]<120||pixels[i+1]>140||pixels[i+2]>90)continue
      const x=(i/4)%w
      const side=Number(x>=w/2)
      sums[side]+=x
      counts[side]++
    }
    return (sums[1]/counts[1]-sums[0]/counts[0]-w/2)*3.9/Math.min(h,w/2)
  },picture.toString('base64'))
}

test('paired projection keeps a one metre offset under one shared camera',async ({page})=>{
  await page.goto('/')
  await expect(page.locator('canvas')).toBeVisible({timeout:3000})
  await expect(page.locator('#facts')).toContainText('1 m')
  expect(await projectedGap(page)).toBeCloseTo(1,1)
  await page.getByText('Orbit right').click()
  await page.getByText('Zoom').click()
  expect(await projectedGap(page)).toBeCloseTo(1.15*Math.cos(Math.PI/6),1)
  await page.getByText('Exchange example').click()
  await page.getByText('Isolate receiver').click()
  await page.getByText('Next').click()
  await page.getByText('Full exchange').click()
  await expect(page.locator('#moment')).toContainText('Sample 8')
  await page.getByText('Contact · 8').click()
  expect(await projectedGap(page)).toBeCloseTo(1,1)
})

test('narrow keyboard and text fallback reopen a later frame',async ({page})=>{
  await page.setViewportSize({width:320,height:700})
  await page.addInitScript(()=>{HTMLCanvasElement.prototype.getContext=()=>null})
  await page.goto('/')
  await page.addStyleTag({content:'html{font-size:200%}'})
  await expect(page.getByText(/3D unavailable/)).toBeVisible()
  await page.getByText('Next').press('Enter')
  await expect(page.locator('#moment')).toContainText('3/2 s')
  await page.reload()
  await expect(page.locator('#moment')).toContainText('Sample 9')
  await expect(page.locator('ol')).toContainText('back layer unavailable')
  await expect(page.locator('#facts')).toContainText('1 m')
  await page.addStyleTag({content:'html{font-size:200%}'})
  expect(await page.evaluate(()=>document.body.scrollWidth)).toBe(320)
  await page.goto('/#wrong')
  await expect(page.getByText(/Replay unavailable/)).toBeVisible()
  await expect(page.locator('canvas')).toHaveCount(0)
  await expect(page.locator('#facts')).toHaveCount(0)
})

test('changed snapshot never paints stale coordinates',async ({page})=>{
  await page.route('**/replay.json',async route=>{
    const response=await route.fetch()
    const json=await response.json()
    json.frames[1].candidate.object[0]=3
    await route.fulfill({response,json})
  })
  await page.goto('/')
  await expect(page.getByText(/Replay unavailable/)).toBeVisible({timeout:2000})
  await expect(page.locator('canvas')).toHaveCount(0)
})

test('narrow zoom keeps the outer ball visible', async ({page})=>{
  await page.setViewportSize({width:320,height:800})
  await page.goto('/')
  await page.getByText('Next').click()
  await page.getByText('Zoom').click()
  expect(await projectedGap(page)).toBeCloseTo(1.15,1)
})

test('graphics loss during illustration restores the recorded sample',async ({page})=>{
  await page.setViewportSize({width:320,height:800})
  await page.goto('/')
  await page.addStyleTag({content:'html{font-size:200%}'})
  await page.getByText('Exchange example').click()
  await expect(page.locator('#legend')).toContainText('19.2 cm')
  await page.getByText('Isolate giver').click()
  await page.getByText('Next').click()
  const url=page.url()
  await page.locator('canvas').evaluate(c=>
    (c as HTMLCanvasElement).getContext('webgl2')!.getExtension('WEBGL_lose_context')!.loseContext())
  await expect(page.getByText(/3D unavailable/)).toBeVisible()
  expect(page.url()).toBe(url)
  await expect(page.locator('h1')).toContainText('ball')
  await expect(page.locator('#facts')).toBeVisible()
  await expect(page.locator('#moment')).toContainText('Sample 9')
})
