// Follow-up checks. Independent of the 19 registered cases and the model scores.
import assert from 'node:assert/strict'
import {pathToFileURL} from 'node:url'
import {resolve} from 'node:path'
const {loadDomainModules} = await import(pathToFileURL(resolve(process.argv[2], 'scripts/utils/load-domain-modules.mjs')))
const {buildSelectedRevisionPlan:plan,applySelectedEdits:apply} = await loadDomainModules('services/revision/selectedRevision')
let allowed=0, blocked=0
for (const eol of ['\n','\r','\r\n','\r\n\r\n','\n\n','\r\n\n']) {
  for (const locks of [['“等。”'],['“等。”','“慢。”'],['🕯灯','第一句\n第二句','“慢。”']]) {
    const n = locks.length+1
    const parts = line => Array.from({length:n}, (_,i) => '甲' + (i===line ? eol : '') + '乙')
    const combine = values => values.map((v,i)=> v+(locks[i]??'')).join('')
    for (let from=0; from<n; from++) {
      const original = combine(parts(from))
      const p = plan(original,[{text:original,keep:[...locks].reverse()}])
      for (let to=0; to<n; to++) {
        const edited=parts(to).map(s=>s.replace('甲','新'))
        const patch={edits:edited.map((text,i)=>({id:'s1.'+(i+1),text}))}
        assert.equal(apply(p,original,patch,false).revisedText,combine(edited))
        allowed++
        if (to!==from) {
          assert.throws(()=>apply(p,original,patch,true),/保留句/)
          blocked++
        } else {
          assert.equal(apply(p,original,patch,true).revisedText,combine(edited))
          allowed++
        }
      }
    }
  }
}
// This checks paragraph membership, not immutable character offsets within a paragraph.
const near=plan('甲\n锁乙',[{text:'甲\n锁乙',keep:['锁']}])
assert.equal(apply(near,'甲\n锁乙',{edits:[{id:'s1.1',text:'甲\n丙'}]},true).revisedText,'甲\n丙锁乙')
console.log(JSON.stringify({allowed,blocked,withinParagraphInsertion:'allowed'}))
