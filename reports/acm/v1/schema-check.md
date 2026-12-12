# 新响应结构能提前识别哪些错误

这是对 v1 **初测**记录做的离线诊断。输入是 303 份既有模型回答。用 JSON Schema 2020-12 验证器，将这些原始回答对照新 [Host](../../../acm/host.py) 的输出结构。不改评分，不额外请求模型。

|任务|原回答数|符合新结构|有不符项的回答|不允许的移出操作|超出审稿或改动条数|
|---|---:|---:|---:|---:|---:|
|工程|102|97|5|37|0|
|小说|111|106|5|6|3|
|账册|90|87|3|8|0|
|合计|303|290|13|51|3|

这些不符项分布在 13 份回答中，一份可以含多次失败操作。其余 290 份中仍有需要业务入口才能识别的问题，例如原句定位不唯一和资料未发布。原记录中未出现任何拒绝的回答，均符合新结构。

新结构限制静态组和确定性组只能读和搜，并提前声明每批审稿与修订条数。原实验按单项动作分别执行，部分移出失败时其他业务仍可能成功。新结构在生成层排除某类回答，可能改变剩余动作、输出长度与后续决策。这次检查不能估算节省多少请求，也没有验证 CLI 是否支持所有新关键字。

## 复现方法

这是可选的独立检查，实测使用 `jsonschema==4.26.0`。运行主程序、评分核算和回放均不依赖该 Python 包。在装有该库的环境里，从项目根目录运行以下 Python 代码。

```python
import json
from collections import Counter

from jsonschema import Draft202012Validator
from acm.archive import evidence
from acm.engine import JOBS
from acm.host import CompatibleCode, task_schema

counts = {name: Counter() for name in JOBS}
for card in evidence("v1")["cards"]:
    s = card["subject"]
    if s["phase"] != "primary":
        continue
    name = s["task"]
    job = (CompatibleCode if name == "code" else JOBS[name])(s["variant"])
    schema = task_schema(job, s["arm"])
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    c = counts[name]
    for step in card["steps"]:
        value = json.loads(step["call"]["answer_text"])
        errors = list(validator.iter_errors(value))
        c["answers"] += 1
        c["match"] += int(not errors)
        c["mismatch"] += int(bool(errors))
        c.update(e.validator for e in errors)
        if not step["rejected"] and all(op["ok"] for op in step["memory"]):
            assert not errors
print(counts)
```
