import {mkdir,copyFile} from 'node:fs/promises'
import {resolve} from 'node:path'

// Serve the reader from the app's origin. The app does not load these
// resources unless the buyer explicitly shares a single tab.
const dest=resolve('public/checkout-reader-7')
await mkdir(dest,{recursive:true})
for(const [source,name] of [
  ['tesseract.js/dist/tesseract.esm.min.js','text.js'],
  ['tesseract.js/dist/worker.min.js','worker.js'],
  ['tesseract.js-core/tesseract-core-simd-lstm.wasm.js','engine.js'],
  ['@tesseract.js-data/eng/4.0.0_best_int/eng.traineddata.gz','eng.traineddata.gz'],
  ['tesseract.js/LICENSE.md','Tesseract.txt'],
  ['tesseract.js-core/LICENSE','Core.txt'],
  ['tesseract.js/dist/tesseract.min.js.LICENSE.txt','Libraries.txt'],
  ['tesseract.js/dist/worker.min.js.LICENSE.txt','Worker.txt']
])await copyFile(resolve('node_modules',source),resolve(dest,name))
