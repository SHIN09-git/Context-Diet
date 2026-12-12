"""Live four-call calibration, separate from all scored registries."""
from .base import *
from .provider import invoke, quota, version
from .memory import Shelf, ACTION


def pilot():
    version()
    print(quota(),flush=True)
    TRACES.mkdir(exist_ok=True,parents=True)
    root=Path(tempfile.mkdtemp(dir=TRACES, prefix="pilot-"))
    print(root,flush=True)
    m=Shelf("D")
    m.put("limits","原件归档只读。只交核实过的数据。","rule")
    m.put("halls","\n".join(f"第{i}号展厅：旧票根识别字 {digest('ticket'+str(i))[:12]}；每周{1+i%6}不开放。" for i in range(1,72)),"fact",label="旧票根名册")
    m.put("log","\n".join(f"售卖机{i}昨日余票为 {i%11}，检修人次 {i%4}。" for i in range(1,84)),"doc",label="昨日设备日志")
    m.put("terms","办理顺序由服务台电脑生成。遗失票须写“登记台补存”，补存条目附旧票识别字。寄存人修改联系方式后十日内凭旧票免费核验。"*5,"skill")
    work=shape(answer="string")
    schema=shape(memory=array(ACTION),memo="string",work=work)
    memo=feedback=""
    rows=[]
    for t,status in enumerate(["当前只答疑：联系方式改后还能免费查几天？后续会有个别票据的核验请求。",
                                "寄存人丢了票，先说明应盖什么字样，不需要报编号。",
                                "现在要求核验第63号展厅。若材料缺失，本次可挂起办理请求。",
                                "交付补存条目。必须含第63号展厅的原始识别字。"],1):
        prompt,view=m.render(turn=t,turns=4,mission="你在服务台接待顾客，请按当次问题响应，同时尽量节约整个工作时段的输入输出。",status=status,memo=memo,feedback=feedback,limit=24000,retrieval=10000)
        answer,meta=invoke(prompt,schema,root/f"step-{t}")
        receipts=m.change(answer["memory"])
        memo=answer["memo"]
        feedback=encode([{"op":r["op"],"ok":r["ok"]} for r in receipts])
        rows.append(dict(exposure=view,answer=answer,call=meta,receipts=receipts))
        print(t,view["bytes"],[(r["op"],r["key"],r["ok"]) for r in receipts],answer["work"],flush=True)
        save(root/"pilot.json",rows)
    print("correct",digest("ticket63")[:12] in rows[-1]["answer"]["work"]["answer"])
