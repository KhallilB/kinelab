import {checkModels,checkRetargeting} from './skin.test.mjs'
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {chromium} from 'playwright'
import {Scene} from 'three'
import {wire} from './wire.js'
import {pose} from './pose.js'

const html = execFileSync('.venv/bin/python', ['examples/reach_view.py'], {encoding:'utf8', maxBuffer:4e6})
for (const notice of ['three.js authors','Khallil Bailey']) assert.ok(html.includes(notice))
const data = JSON.parse(html.split('<script id="motion" type="application/json">')[1].split('</script>')[0])
const figure = wire(new Scene(),0)
for (const frame of [...data.left, ...data.right]) {
  const p = pose(frame)
  assert.equal(Object.keys(p).length, 22)
  for (const [name,y] of Object.entries({spine:.12,chest:.26,upperChest:.44,neck:.54,head:.62})) {
    assert.ok(p[name].distanceTo(p.hips.clone().setY(p.hips.y+y)) < 1e-8, name)
  }
  figure.draw(frame)
  const [observed,inferred] = figure.group.children
  assert.ok(inferred.material.opacity < observed.material.opacity)
  assert.equal(observed.geometry.attributes.instanceStart.count,12*8)
  assert.deepEqual(p.hips.toArray(), frame[0])
  for (const [i, side] of ['right','left'].entries()) {
    const collar = p.hips.clone().add({x:i ? .065 : -.065,y:.51,z:0})
    assert.ok(p[side+'Shoulder'].distanceTo(collar)<1e-8)
    assert.deepEqual(p[side+'Toes'].clone().sub(p[side+'Foot']).toArray().map(x=>+x.toFixed(6)),[0,-.045,.16])
    for (const [j, bone] of ['UpperArm','LowerArm','Hand','UpperLeg','LowerLeg','Foot'].entries()) {
      const index = (j < 3 ? 3 : 6) + i*3 + j
      assert.deepEqual(p[side+bone].toArray(), frame[index])
    }
  }
}

await checkRetargeting([...data.left,...data.right])

for (const graphics of [true,false]) {
  const browser = await chromium.launch({args:[graphics?'--enable-unsafe-swiftshader':'--disable-webgl']})
  try {
    const page = await browser.newPage({viewport:{width:980,height:740}})
    const errors = []
    page.on('pageerror', e=>errors.push(e.message))
    page.on('request', r=>errors.push(r.url()))
    await page.setContent(html)
    const time = page.getByRole('slider')
    assert.equal(await time.inputValue(),'0')
    assert.equal(await page.locator('canvas').isVisible(),graphics)
    assert.equal(await page.locator('#notice').isVisible(),!graphics)
    for (const rate of ['1×','0.5×']) {
      const button = page.getByRole('button',{name:'Playback speed '+rate,exact:true})
      assert.equal(await button.count(),1,rate)
      await button.click()
    }
    await page.getByRole('button',{name:'Play',exact:true}).click()
    await page.waitForFunction(()=>document.querySelector('#time').valueAsNumber>0)
    await time.press('Home')
    await time.press('ArrowRight')
    assert.equal(await time.inputValue(),'1')
    await time.evaluate(t=>{t.value=25;t.dispatchEvent(new Event('input'))})
    if (graphics) await page.getByText('Side',{exact:true}).click()
    assert.equal(await time.inputValue(),'25')
    for (const clip of [data.left,data.right]) {
      assert.ok((await page.locator('#reading').textContent()).includes(clip[25][5][1].toFixed(2)))
    }
    assert.equal(await page.locator('#choose').isVisible(),graphics)
    if(graphics) {
      await page.locator('#three').click()
      await checkModels(page,html)
    }
    await page.setViewportSize({width:320,height:650})
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await page.getByRole('button',{name:'Return to the start'}).click()
    assert.equal(await time.inputValue(),'0')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
console.log('Both reaches, mapped joints, playback, keyboard, aligned camera, narrow layout and text passed')
