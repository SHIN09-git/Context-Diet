// Only evaluate the pinned, public definition graph. Never instantiate an Agent runtime.
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'

const [op, root] = process.argv.slice(2)
const require = createRequire(resolve('.lab/deps/package.json'))
const {build} = require('esbuild')
const ts = require('typescript')

async function domain(...paths) {
  const result = await build({
    stdin: {contents: paths.map(path => 'export * from ' + JSON.stringify('./src/' + path)).join('\n'),
            resolveDir: root}, bundle: true, write: false, platform: 'node', format: 'esm', target: 'node22',
    nodePaths: [resolve('.lab/deps/node_modules')], packages: 'external',
    define: { 'import.meta.url': JSON.stringify(pathToFileURL(resolve('.lab/deps/package.json')).href) }
  })
  return import('data:text/javascript;base64,' + Buffer.from(result.outputFiles[0].contents).toString('base64'))
}

function literals(file) {
  const src = ts.createSourceFile(file, readFileSync(resolve(root, file), 'utf8'), ts.ScriptTarget.Latest, true)
  const rows = []
  function visit(n) {
    if (ts.isStringLiteralLike(n) || ts.isTemplateHead(n) || ts.isTemplateMiddle(n) || ts.isTemplateTail(n)) {
      const value = n.text.trim()
      const named = n.parent.getText(src).slice(0, 80)
      const onPromptPath = /Prompt|Skill|RevisionAI|WritingRequest|[Pp]rompt|[Cc]ontext[Bb]uilder/.test(file)
      if (value.length >= 4 && /[\u3400-\u9fff]|[A-Za-z]+ [a-z]+/.test(value) &&
          (onPromptPath || /description:|systemPrompt|instruction:|prompt:/.test(named) ||
           /你是|只输出|只返回|严禁|不要|务必|必须|禁止|不得|不允许|不能|请根据|请严格|不应|you are |must |do not |never /i.test(value))) {
        const line = src.getLineAndCharacterOfPosition(n.getStart(src)).line + 1
        const role = /[Tt]ools\//.test(file) && /description:/.test(named) ? 'descriptor'
          : (onPromptPath || /你是|只输出|请根据|只返回|prompt:/i.test(named + value)) ? 'prompt' : 'candidate'
        rows.push({line, value, role})
      }
    }
    ts.forEachChild(n, visit)
  }
  visit(src)
  return rows
}

if (op === 'scan') {
  const {AGENT_TOOL_DEFINITIONS} = await domain('agent/tools/agentToolDefinitions')
  const files = JSON.parse(readFileSync(0, 'utf8'))
  const strings = Object.fromEntries(files.map(path => [path, literals(path)]).filter(([,rows]) => rows.length))
  console.log(JSON.stringify({tools: AGENT_TOOL_DEFINITIONS, strings}))
} else if (op === 'fixture') {
  const {revisionMessages, buildSelectedRevisionPlan, LESS_AI_TONE_REVISION_GUIDANCE} =
    await domain('services/revision/selectedRevision', 'services/ai/RevisionAI', 'services/ai/LessAiToneSkill')
  const {source, selections, intent, context} = JSON.parse(readFileSync(0, 'utf8'))
  const plan = buildSelectedRevisionPlan(source, selections)
  const messages = revisionMessages({type:'reduce_ai_tone', instruction:intent, revisionScope:'local',
      selectionPlan:plan, fullChapterText:source, selectionReferenceScope:'full_chapter'}, context)
  console.log(JSON.stringify({messages, guidance: LESS_AI_TONE_REVISION_GUIDANCE, plan}))
} else if (op === 'apply') {
  const {buildSelectedRevisionPlan, applySelectedEdits} = await domain('services/revision/selectedRevision')
  const {source, selections, answer} = JSON.parse(readFileSync(0, 'utf8'))
  const plan = buildSelectedRevisionPlan(source, selections)
  try {
    console.log(JSON.stringify(applySelectedEdits(plan, source, answer, true)))
  } catch (e) {
    console.log(JSON.stringify({rejected:e.message}))
  }
} else {
  throw Error('unknown operation')
}
