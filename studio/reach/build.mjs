import {mkdirSync, readFileSync, writeFileSync} from 'node:fs'
import {build} from 'vite'

const licenses = ['studio/node_modules/three/LICENSE','examples/KBUI-LICENSE.txt']
const banner = licenses.map(file=>'/*! '+readFileSync(file,'utf8')+' */').join('\n')
const [bundle] = await build({
  root: 'studio/reach',
  build: {
    lib: {name:'Reach', entry:'view.js', formats:['iife'], fileName:()=>'viewer.js'},
    write:false,
  },
})
const [entry] = bundle.output
if (entry.type !== 'chunk' || bundle.output.length !== 1) throw Error('Expected one viewer script')
mkdirSync('studio/reach/dist',{recursive:true})
writeFileSync('studio/reach/dist/viewer.js', banner+'\n'+entry.code)
