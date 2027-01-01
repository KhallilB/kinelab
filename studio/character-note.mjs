import {chromium, expect} from '@playwright/test'
import {execFileSync} from 'node:child_process'
import {mkdtempDisposableSync, readFileSync, writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {test} from 'node:test'
import {pathToFileURL} from 'node:url'

test('the reason stays with its pin through a detour and a fresh review', async t => {
  const temp = mkdtempDisposableSync(tmpdir() + '/note-check-')
  t.after(() => temp.remove())
  const root = temp.path
  const run = (...args) => execFileSync(
    '.venv/bin/python', ['examples/character_note.py', root, ...args], {encoding:'utf8'}
  )
  const browser = await chromium.launch()
  t.after(() => browser.close())
  const page = await browser.newPage({viewport:{width:320,height:780}})
  const open = async () => {
    const file = pathToFileURL(root + '/review.html')
    const base = pathToFileURL(process.cwd() + '/')
    writeFileSync(file, run().replace('<meta charset', `<base href="${base.href}"><meta charset`))
    await page.goto(file.href)
    await page.addStyleTag({content:'svg {display:none}'})
  }
  const button = name => page.getByRole('button', {name})
  const add = page.getByText('Add a note', {exact:true}).filter({visible:true})
  const note = page.getByRole('textbox')
  const variation = page.getByRole('combobox',{name:'Variation'})
  await open()
  await expect(variation).toBeVisible()
  await add.press('Enter')
  await button('Cancel note').press('Enter')
  await expect(note).toHaveCount(0)
  await add.press('Enter')
  await page.getByRole('radio',{name:'Revise'}).press('Space')
  await note.pressSequentially('Check the rebound')
  await variation.press('s')
  await expect(variation).toHaveValue('steady')
  await add.press('Enter')
  await expect(note).toHaveValue('')
  await variation.press('t')
  await expect(note).toHaveValue('Check the rebound')
  await button('Inspect the last reversal').press('Enter')
  await expect(page.getByRole('heading',{name:/ticks 21–22/})).toBeFocused()
  await button(/Return to/).press('Enter')
  await expect(note).toHaveValue('Check the rebound')
  for (const confirm of [false,true]) {
    page.once('dialog', d => confirm ? d.accept() : d.dismiss())
    await button('Cancel note').press('Enter')
    if (!confirm) await expect(note).toHaveValue('Check the rebound')
  }
  await add.press('Enter')
  await expect(note).toHaveValue('')
  await page.getByRole('radio',{name:'Discard'}).press('Space')
  await note.pressSequentially('Too abrupt')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
  async function downloadDraft() {
    const download = page.waitForEvent('download')
    await button('Download draft').press('Enter')
    return (await download).path()
  }
  const receipt = JSON.parse(run('--import-note', await downloadDraft()))
  await open()
  await page.getByText(/Discard · Turn · first recording · entry · ticks 10–11/).press('Enter')
  await expect(page.getByText('Too abrupt')).toBeVisible()
  await expect(page.getByText(receipt.reference)).toBeVisible()
  await variation.press('s')
  await button('Show saved pin').press('Enter')
  await expect(variation).toHaveValue('turn')
  await expect(page.getByText('Too abrupt')).toHaveCount(1)
  await add.press('Enter')
  await page.getByRole('radio',{name:'Keep'}).press('Space')
  const pasted = 'Move 3\u202fcm earlier'
  const downloads = []
  page.on('download', file => downloads.push(file))
  await note.fill(pasted)
  await button('Download draft').press('Enter')
  await expect(note).toHaveValue(pasted)
  expect(await note.evaluate(input => input.validationMessage)).toContain('U+202F')
  await expect(note).toBeFocused()
  await note.fill('Move 3 cm earlier')
  expect(await note.evaluate(input => input.validationMessage)).toBe('')
  const next = JSON.parse(readFileSync(await downloadDraft(), 'utf8'))
  expect(downloads).toHaveLength(1)
  expect(next.note).toBe('Move 3 cm earlier')
  expect(next.previous).toBe(receipt.reference)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})
