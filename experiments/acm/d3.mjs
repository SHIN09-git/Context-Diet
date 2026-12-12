// Compile only an in-memory source map. Candidate JavaScript runs inside a fresh
// QuickJS Wasm context, never inside Node or the Python controller.
import {readFileSync} from "node:fs";
import {build} from "esbuild";
import {getQuickJS, shouldInterruptAfterDeadline} from "quickjs-emscripten";
import {posix} from "node:path";
const {files, cases, regression} = JSON.parse(readFileSync(0,"utf8"));
const quick = await getQuickJS();

async function compile() {
  const result = await build({
    entryPoints:["src/index.js"], write:false, bundle:true, platform:"neutral",
    target:"es2020",format:"iife",globalName:"__lib",logLevel:"silent",
    plugins:[{name:"memory",setup(b) {
      b.onResolve({filter:/.*/}, args => {
        const path = args.importer ? posix.join(posix.dirname(args.importer),args.path) : args.path;
        if (!Object.hasOwn(files,path) || !/^src\/[\w-]+\.js$/.test(path))
          return {errors:[{text:"Only supplied src/*.js modules are available"}]};
        return {path,namespace:"inmemory"};
      });
      b.onLoad({filter:/.*/,namespace:"inmemory"},args => ({contents:files[args.path],loader:"js"}));
    }}]
  });
  return result.outputFiles[0].text;
}

function isolated(src) {
  const vm=quick.newContext();
  vm.runtime.setMemoryLimit(24*1024*1024);
  vm.runtime.setMaxStackSize(512*1024);
  vm.runtime.setInterruptHandler(shouldInterruptAfterDeadline(Date.now()+1200));
  try {
    const r=vm.evalCode(src,"experiment.js");
    if (r.error) {
      r.error.dispose();
      return {error:"execution failed or exhausted sandbox limit"};
    }
    try {
      if (vm.typeof(r.value)!=="string") return {error:"invalid output"};
      const text=vm.getString(r.value);
      if (text.length>180000) return {error:"output too large"};
      return JSON.parse(text);
    } finally {r.value.dispose();}
  } catch {return {error:"invalid sandbox return"};}
  finally {vm.dispose();}
}

// A case contains input and a requested observation only. The controller holds expected answers.
function observe(d, c) {
  let reads=0,closed=false,called=[], metadata=[], rows=[], thrown=null;
  function* chunks() {
    try {
      for (const part of c.chunks) { reads++; yield part; }
      if(c.fault) throw new Error("upstream");
    } finally {closed=true;}
  }
  const f=(value,i,...rest)=>{
    const info=c.objects?rest[1]:rest[0];
    called.push([i,c.objects?rest[0]:null]);
    metadata.push(info ? [info.start,info.end,info.line] : null);
    if(c.map==="filter") return i===0?null:i===1?false:i===2?0:i===3?"":value;
    if(c.map==="throw") throw Error("converter");
    if(c.map==="typed") return d.autoType(value);
    return value;
  };
  let eager=null;
  try {
    const key=c.objects?"parseChunks":"parseRowsChunks";
    const parser=c.format?d.dsvFormat(c.sep)[key]:d[c.sep==="\t"?
      (c.objects?"tsvParseChunks":"tsvParseRowsChunks"):(c.objects?"csvParseChunks":"csvParseRowsChunks")];
    if(typeof parser!=="function") return {error:"missing export"};
    const stream=parser(chunks(),c.map==="none"?undefined:f,c.options||{});
    eager=reads;
    for(const item of stream) {
      rows.push(item);
      if(c.take && rows.length>=c.take) break;
      if(rows.length>500) throw Error("runaway");
    }
  } catch(e) {
    thrown={kind:String(e?.name||"Error"),message:String(e?.message||"").slice(0,120),
            offset:e?.offset??null,line:e?.line??null};
  }
  return {rows,called,metadata,reads,closed,eager,thrown};
}

function suites() {
  const get=p=>readFileSync(new URL("./d3/test/"+p,import.meta.url),"utf8");
  const fixtures=Object.fromEntries(["csv","tsv","psv"].map(t=>["test/data/sample."+t,get("data/sample."+t)]));
  const setup=String.raw`
    let passed=0, failed=[], skipped=[];
    function same(a,b) {
      if(Object.is(a,b)) return true;
      if(!a||!b||typeof a!=="object"||typeof b!=="object"||Array.isArray(a)!==Array.isArray(b)) return false;
      const keys=Object.keys(a);
      return keys.length===Object.keys(b).length && keys.every(k=>Object.hasOwn(b,k)&&same(a[k],b[k]));
    }
    function eq(a,b){if(!same(a,b))throw Error("not equal");}
    const assert={deepStrictEqual:eq,strictEqual(a,b){if(a!==b)throw Error("not strict equal");}};
    const readFileSync=name=>fixtures[name];
    function table(rows,columns) {rows.columns=columns;return rows;}
    function it(name,fn){
      if(/csv-spectrum|converts dates to ISO 8601/.test(name)) {skipped.push(name);return;}
      try {fn();passed++;}catch {failed.push(name);}
    }
  `;
  const groups=["csv","tsv","dsv"].map(name=>{
    const suite=get(name+"-test.js")
      .replace(/import (\{[^}]+\}) from "d3-dsv";/g,"const $1=__lib;")
      .replace(/^import .*;$/gm,"");
    return "(()=>{"+suite+"\n})();";
  });
  return "const fixtures="+JSON.stringify(fixtures)+";"+setup+groups.join("\n")+
         "\nJSON.stringify({passed,failed,skipped});";
}

async function main(){
  let lib;
  try {lib=await compile();}
  catch(e) {return {error:e.errors?.[0]?.text?.slice(0,220)||"bundle failed"};}
  const result={compiled:true};
  if (regression) result.regression=isolated(lib+"\n"+suites());
  // Reset per group so that a module with mutable state cannot influence another group.
  result.batches={};
  for (const [name, batch] of Object.entries(cases)) {
    const script = "\nconst observe="+observe.toString()+";\nJSON.stringify("+
      JSON.stringify(batch)+".map(item=>observe(__lib,item)));";
    result.batches[name]=isolated(lib+script);
    if (result.batches[name]?.error) break;
  }
  return result;
}
console.log(JSON.stringify(await main()));
