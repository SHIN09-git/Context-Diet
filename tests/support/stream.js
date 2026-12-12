// Positive control for the test instruments. This module is never supplied to a worker.
export function stream(delim) {
  function* parseRowsChunks(chunks, f, opts={}) {
    let start=0, line=1, sourceLine=1, offset=0, record=0, lastCR=false;
    let values=[], field="", mode="new", content=false;
    function emit() {
      const row=values.concat(field), span={start,end:offset,line:sourceLine};
      values=[];field=""; mode="new";content=false;
      return f ? f(row,record++,span) : row;
    }
    function bad() {
      throw Object.assign(new SyntaxError("bad quote"),{line,offset});
    }
    for (const chunk of chunks) {
      for (let i=0; i<chunk.length; i++, offset++) {
        const c=chunk[i];
        if (!offset && c==="\ufeff" && opts.stripBOM) {start++;continue;}
        const newline=c==="\n" || c==="\r";
        const continuation=lastCR && c==="\n";
        lastCR=c==="\r";
        if (mode==="quote") {
          if (c==='"') mode="end";
          else field+=c;
          if (newline && !continuation) line++;
          continue;
        }
        if (continuation) {start++;continue;}
        if (newline) {
          if (mode!=="skip") {const v=emit(); if(v!=null) yield v;}
          else mode="new";
          start=offset+1;sourceLine=++line;continue;
        }
        if (mode==="skip") continue;
        if (offset===start && opts.comments && c==="#") {mode="skip";continue;}
        content=true;
        if (mode==="end" && c==='"') {mode="quote";field+='"';continue;}
        if (c===delim) {values.push(field);field="";mode="new";continue;}
        if (mode==="new" && c==='"') {mode="quote";continue;}
        if (opts.strict && (c==='"'||mode==="end")) bad();
        mode="text";field+=c;
      }
    }
    if (mode==="quote" && opts.strict) bad();
    if (content) {const v=emit();if(v!=null) yield v;}
  }
  function parseChunks(chunks,f,options) {
    let names;
    return parseRowsChunks(chunks,(row,i,span)=>{
      if(!names) {names=row;return;}
      const value=Object.fromEntries(names.map((key,idx)=>[key,row[idx]??""]));
      return f ? f(value,i-1,names,span) : value;
    },options);
  }
  return {parseRowsChunks,parseChunks};
}
