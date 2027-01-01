import {createHash} from 'node:crypto'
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
  await page.getByText('Reset view').press('Enter')
  expect(await projectedGap(page)).toBeCloseTo(1,1)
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

test.describe('cited playback',()=>{
  test.use({viewport:{width:320,height:180},hasTouch:true,reducedMotion:'reduce'})
  test('return to the pin, then step once per moment',async ({page})=>{
    await page.goto('/')
    const moment=page.locator('#moment')
    const selected=page.locator('ol [aria-current=time]')
    await expect(moment).toContainText('Paused')
    await expect(selected).toContainText(/Sample 8.*Ball gap 1 m.*Contact.*No estimate/,{timeout:1500})
    const pin=page.url()
    await page.keyboard.press('Tab')
    await page.keyboard.press('Tab')
    await expect(page.getByText('Previous',{exact:true})).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(moment).toContainText('7/6 s')
    await expect(page.locator(':focus')).toBeInViewport()
    await page.getByText('Play',{exact:true}).press('Enter')
    await expect(moment).toHaveAttribute('aria-live','off')
    await page.keyboard.press('Space')
    await expect(moment).toContainText('Paused')
    await page.getByText('Play',{exact:true}).press('Enter')
    await expect(moment).toContainText(/Paused.*Sample 9/)
    await page.getByText('Contact · 8').tap()
    expect(page.url()).toBe(pin)
    await page.getByText('Next',{exact:true}).press('Enter')
    await expect(selected).toContainText(/Sample 9.*3\/2 s.*back layer unavailable/)
    await expect(page.getByText('Contact · 8')).toBeFocused()
    await expect(page.locator(':focus')).toBeInViewport()
    await page.keyboard.press('ArrowLeft')
    await expect(moment).toContainText('Sample 8')
    expect(await page.evaluate(()=>document.body.scrollWidth)).toBe(320)
  })

  test('compare inputs without moving the recording',async ({page})=>{
    await page.goto('/')
    await page.getByText('Previous',{exact:true}).press('Enter')
    const url=page.url()
    expect(await projectedGap(page)).toBeCloseTo(1,1)
    await page.getByRole('button',{name:'Use estimate'}).press('Enter',{timeout:1500})
    expect(await projectedGap(page)).toBeCloseTo(-.25,1)
    await page.setViewportSize({width:800,height:600})
    expect(await projectedGap(page)).toBeCloseTo(-.25,1)
    await expect(page.locator('.frames b')).toHaveText(['Estimate','Candidate'])
    await expect(page.locator('#moment')).toContainText('Estimate error 0.25 m against candidate')
    await page.getByRole('button',{name:'Use baseline'}).press('Enter')
    await expect(page.locator('#moment')).toContainText('Baseline gap 1 m against candidate')
    expect(await projectedGap(page)).toBeCloseTo(1,1)
    await page.getByRole('button',{name:'Use estimate'}).press('Enter')
    await expect(page.locator('#facts')).toContainText(/1 m.*0.25 m.*Uncertainty 0.25 m/)
    expect(await projectedGap(page)).toBeCloseTo(-.25,1)
    expect(page.url()).toBe(url)
    await page.getByText('Contact · 8').tap()
    await expect(page.locator('#moment')).toContainText('No estimate')
    await expect(page.locator('canvas')).toBeHidden()
    await page.getByRole('button',{name:'Use baseline'}).press('Enter')
    expect(await projectedGap(page)).toBeCloseTo(1,1)
    await expect(page.locator('#facts')).not.toContainText('0.25 m')
  })
})

test('irregular times keep the middle estimate missing without graphics',async ({page,request})=>{
  const data=await (await request.get('/replay.json')).json()
  for(const [index,time] of ['0','1/25','3/25'].entries()) data.frames[index].seconds=time
  const body=JSON.stringify(data)
  const pin=createHash('sha256').update(body).digest('base64')
  await page.route('**/replay.json',route=>route.fulfill({body,contentType:'application/json'}))
  await page.route('/',async route=>{
    const response=await route.fetch()
    await route.fulfill({response,body:(await response.text()).replace(/data-digest="[^"]+"/,'data-digest="'+pin+'"')})
  })
  await page.addInitScript(()=>{HTMLCanvasElement.prototype.getContext=()=>null})
  await page.goto('/')
  await page.getByRole('button',{name:'Sample 9'}).press('Enter',{timeout:2000})
  await expect(page.locator('#moment')).toContainText('3/25 s')
  await expect(page.getByText('Next',{exact:true})).toBeDisabled()
  await page.getByText('Previous',{exact:true}).press('Enter')
  await expect(page.locator('ol [aria-current=time]')).toContainText(/1\/25 s.*No estimate/)
  await expect(page.locator('#facts')).not.toContainText('0.25 m')
  await page.getByRole('button',{name:'Sample 7'}).press('Enter')
  await expect(page.locator('#moment')).toContainText('0 s')
  await expect(page.getByText('Previous',{exact:true})).toBeDisabled()
})

test('a missing estimate moves camera focus to the playback control',async ({page})=>{
  await page.goto('/')
  await page.getByText('Previous',{exact:true}).press('Enter')
  await page.getByRole('button',{name:'Use estimate'}).press('Enter')
  await page.clock.install()
  await page.clock.pauseAt(new Date(Date.now()+1000))
  await page.getByText('Play',{exact:true}).press('Enter')
  await page.keyboard.press('Tab')
  await expect(page.getByText('Orbit left')).toBeFocused()
  await page.clock.runFor(668)
  await expect(page.locator('#moment')).toContainText('No estimate')
  await expect(page.getByText('Pause',{exact:true})).toBeFocused({timeout:1200})
  await page.keyboard.press('Space')
  await expect(page.getByText('Play',{exact:true})).toBeFocused()
})

test('draft arrow keys still work at an endpoint',async ({page})=>{
  await page.goto('/')
  await page.getByText('Try a character change').press('Enter')
  await page.getByText('Previous',{exact:true}).press('ArrowLeft')
  await expect(page.locator('#moment')).toContainText('Sample 7')
  await page.keyboard.press('ArrowRight')
  await expect(page.locator('#moment')).toContainText('Sample 8',{timeout:1200})
})
