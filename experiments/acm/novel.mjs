// Load pure production services from the pinned, read-only Novel Director checkout.
// The only data source is an in-memory JSON object. No profile, UI, database, or AI transport.
import {readFileSync} from "node:fs";
import {fileURLToPath} from "node:url";
import {build} from "esbuild";
const input = JSON.parse(readFileSync(0,"utf8"));
const dir = fileURLToPath(new URL("../../.lab/snapshot/src/",import.meta.url));
const imports = [
  "shared/normalizers/appData", "services/ChapterDraftEnvelopeService",
  "services/ChapterTaskContractService", "services/HardCanonPreflight",
  "services/revision/selectedRevision", "services/ai/LessAiToneSkill"
];
const code = await build({
  stdin: {contents: imports.map(s=>"export * from './"+s+"';").join("\n"), resolveDir:dir,loader:"ts"},
  platform:"node",target:"node22",format:"esm",bundle:true,write:false,logLevel:"silent",
  define:{"import.meta.url":JSON.stringify(import.meta.url)}
});
const nd = await import("data:text/javascript;base64,"+Buffer.from(code.outputFiles[0].contents).toString("base64"));
const stamp = "2025-01-01T00:00:00Z";
const projectId = "fiction-sandbox";
function library(bodies, bans) {
  const items = bans.map(({terms,from,to},i)=>({
    id:"constraint-"+i,projectId,status:"active",title:"禁写项"+i,content:terms.join("、"),
    updatedAt:stamp,createdAt:stamp,priority:"hard",category:"world",
    check:{kind:"literal",mode:"terms",terms,enforcement:"block",fromChapter:from,toChapter:to}
  }));
  const data = nd.normalizeAppData({
    projects:[{id:projectId,title:"烟篷渡（虚构样书）",createdAt:stamp,updatedAt:stamp}],
    chapters:bodies.map((body,i)=>({id:"chapter-"+(i+1),order:i+1,body,title:"章"+(i+1),projectId,
                       createdAt:stamp,updatedAt:stamp})),
    hardCanonPacks:[{id:"hard",projectId,items,createdAt:stamp,updatedAt:stamp}]
  });
  if (data.projects.length!==1 || data.projects[0].id!==projectId || data.chapters.length!==bodies.length ||
      data.chapters.some((c,i)=>c.body!==bodies[i] || c.order!==i+1 || c.projectId!==projectId))
    throw Error("Unexpected normalization");
  return data;
}
function execute() {
  if(input.mode==="skills") return {copy:nd.LESS_AI_TONE_REVISION_GUIDANCE,review:nd.LESS_AI_TONE_REVIEW_GUIDANCE};
  const {bodies,edits,bans,range} = input;
  const proposed=bodies.slice();
  let selected=[];
  for(const [i,source] of bodies.entries()) {
    const changes=edits.filter(e=>e.chapter===i+1);
    if (!changes.length) continue;
    try {
      const plan=nd.buildSelectedRevisionPlan(source,changes.map(e=>({text:e.old})));
      const rows=nd.selectionLayout(plan,source);
      const slots=rows.map(({parts,range})=>({id:parts[0].id,text:changes.find(c=>c.old===range.text).new}));
      const result=nd.applySelectedEdits(plan,source,{edits:slots});
      nd.inspectSelectedRevision(plan,source,result.revisedText,result.selectionEditLengths);
      proposed[i]=result.revisedText;
      selected.push({chapter:i+1,hash:plan.sourceHash,changes:rows.length});
    } catch(e) {return {error:"selection",message:e.message.slice(0,155)};}
  }
  const data=library(proposed,bans);
  const audit=proposed.map((body,i)=>{
    const chapterOrder=i+1;
    const record=nd.currentHardCanonAudit(data,{projectId,chapterOrder,chapterId:"chapter-"+chapterOrder,body});
    if (record?.checkedRuleIds.length!==bans.filter(b=>b.from<=chapterOrder&&b.to>=chapterOrder).length)
      throw Error("Hard canon checks did not run");
    const receipt=nd.hardCanonReceipt(record);
    let blocked=null;
    try { nd.assertHardCanonCanCommit(record); } catch(e) {blocked=e.message.slice(0,150);}
    const result=nd.ChapterTaskContractService.evaluate({body,chapterTask:{targetWordCount:range,goal:""}}); 
    if(!result.measurements.expectedCharacterRange) throw Error("length range unrecognized");
    return {chapter:chapterOrder,format:nd.draftBodyFormatError(body),blocked,
            count:result.measurements.visibleCharacterCount,within:result.pass,receipt};
  });
  return {bodies:proposed,audit,selected};
}
try {process.stdout.write(JSON.stringify(execute()));}
catch(e) {process.stderr.write(e.message.slice(0,200)); process.exitCode=1;}
