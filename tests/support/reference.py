from pathlib import Path
from acm.code import SRC


def reference():
    files = SRC.copy()
    files["src/chunks.js"] = Path(__file__).with_name("stream.js").read_text("utf8")
    files["src/dsv.js"] = 'import {stream} from "./chunks.js";\n'+files["src/dsv.js"].replace(
        "    parse: parse,", "    ...stream(delimiter),\n    parse: parse,")
    for tag in ["csv","tsv"]:
        files[f"src/{tag}.js"]+=f"export const {tag}ParseRowsChunks={tag}.parseRowsChunks,{tag}ParseChunks={tag}.parseChunks;\n"
        files["src/index.js"]+=f'export {{{tag}ParseRowsChunks,{tag}ParseChunks}} from "./{tag}.js";\n'
    return files
