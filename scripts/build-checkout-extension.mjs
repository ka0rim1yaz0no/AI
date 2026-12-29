// Bundle only local reader code. Build this before Vite copies public/.
import {execFileSync} from 'node:child_process'
import {copyFile,mkdir,mkdtemp,readdir,rmdir,unlink} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join,resolve} from 'node:path'
import {fileURLToPath} from 'node:url'
import {rollup} from 'rollup'

const root=fileURLToPath(new URL('../',import.meta.url))
const source=join(root,'checkout-extension')
const output=join(root,'public','AISSISTLY-Checkout.zip')

export async function bundleExtension(dir){
  await mkdir(dir,{recursive:true})
  for(const file of ['manifest.json','README.txt'])await copyFile(join(source,file),join(dir,file))
  for(const file of ['app.js','order.js','worker.js']){
    const bundle=await rollup({input:join(source,file),onwarn:warning=>{throw new Error(warning.message)}})
    try{
      await bundle.write({file:join(dir,file),format:'iife'})
    }finally{await bundle.close()}
  }
}

export async function cleanBundle(dir){
  for(const name of await readdir(dir))await unlink(join(dir,name))
  await rmdir(dir)
}

if(process.argv[1]&&resolve(process.argv[1])===fileURLToPath(import.meta.url)){
  const dir=await mkdtemp(join(tmpdir(),'AISSISTLY-Checkout-'))
  const archive=dir+'.zip'
  try{
    await bundleExtension(dir)
    if(process.platform==='win32'){
      execFileSync('powershell.exe',['-NoProfile','-NonInteractive','-Command',
        "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::CreateFromDirectory($env:CHECKOUT_SOURCE,$env:CHECKOUT_ZIP)"],
        {env:{...process.env,CHECKOUT_SOURCE:dir,CHECKOUT_ZIP:archive},windowsHide:true})
    }else{
      execFileSync('python3',['-m','zipfile','-c',archive,...await readdir(dir)],{cwd:dir})
    }
    await copyFile(archive,output)
    console.log('Created',output)
  }finally{
    await cleanBundle(dir)
    await unlink(archive).catch(e=>{if(e.code!=='ENOENT')throw e})
  }
}
