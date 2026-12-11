// Hidden cases, run outside the model's visible directory.
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
const require = createRequire(resolve('.lab/deps/package.json'))
const {buildSync} = require('esbuild')
const root = process.argv[2]
const compiled = buildSync({entryPoints:[resolve(root,'src/services/revision/selectedRevision.ts')],
  bundle:true, format:'cjs', platform:'neutral', write:false, target:'es2022'})
const source = compiled.outputFiles[0].text
const {buildSelectedRevisionPlan:plan, applySelectedEdits:apply, inspectSelectedRevision:inspect} =
  runInNewContext('const module = {};\n' + source + '\nmodule.exports', {}, {codeGeneration:{strings:false,wasm:false}})
const results = {}
const rejects = fn => {try {fn(); return false} catch {return true}}
const lock = '“明早再来。”'
function edit(before, after, left, right, preserve=true, locked=lock) {
  const excerpt = before + locked + after
  const body = '前🕯' + excerpt + '\r\n后。'
  const p = plan(body,[{text:excerpt,keep:[locked]}])
  const changes = {edits:[{id:'s1.1',text:left},{id:'s1.2',text:right}]}
  return apply(p,body,changes,preserve).revisedText === '前🕯' + left + locked + right + '\r\n后。'
}
for (const [name, eol] of [['lf','\n'],['crlf','\r\n'],['cr','\r'],['blank','\n\n']]) {
  results[name] = rejects(() => edit('甲'+eol,'乙','甲',eol+'乙'))
  results[name+'Reverse'] = rejects(() => edit('甲',eol+'乙','甲'+eol,'乙'))
}
results.twoLocks = rejects(() => {
  const body = '甲\n锁一中锁二乙'
  apply(plan(body, [{text:body,keep:['锁二','锁一']}]),body,
      {edits:[{id:'s1.1',text:'甲'}, {id:'s1.2',text:'中\n'}]},true)
})
results.multilineLock = rejects(() => edit('甲\n','乙','甲','\n乙',true,'“一”\n“二”'))
results.allowed = edit('甲\r\n','乙','甲改\r\n','乙改')
results.inlineDeletion = edit('冗词','乙','','乙')
results.normalRevision = edit('甲\n','乙','甲','\n乙',false)
results.blankGuard = rejects(() => edit('甲\n乙','丙','甲\n','丙',true,'\n对白'))
const original = '甲外乙', p = plan(original,[{text:'甲'}])
results.stale = rejects(() => apply(p,original+'！',{edits:[{id:'s1.1',text:'改'}]}))
results.outside = rejects(() => inspect(p,original,'改越界',[1]))
results.lock = rejects(() => inspect(plan('甲锁乙',[{text:'甲锁乙', keep:['锁']}]),'甲锁乙','改错乙',[1,1]))
results.unknown = rejects(() => apply(p,original,{edits:[{id:'s9.8',text:'错'}]}))
results.duplicate = rejects(() => edit('甲','乙',lock+'甲','乙'))
console.log(JSON.stringify(results))
