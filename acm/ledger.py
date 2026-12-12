"""Delayed recall, joins and revisions. Every answer is derived outside the worker."""
from __future__ import annotations

import random
from .base import DATA, Job, array, check, digest, encode, field, load, shape, size

SPEC=load(DATA/"ledger.json")
ZONES="ABCDEFGH"
DEPTS="南北东西"
DATES=(1,3,5,7)
RATES=(3,9,4,7)


def generate(variant):
    rng=random.Random(19202+variant)
    def seal(tag):
        return digest(f"{tag}/{variant}/virtual-library")[:12]
    def indent(x):
        return f"L{x:03}"
    bags={indent(i):dict(destination=rng.choice(DEPTS),limit=rng.randrange(10,24),
                         rebate=rng.randrange(0,12),stub=seal("bag"+str(i))) for i in range(1,97)}
    base={}
    for zone in ZONES:
        for i in range(1,25):
            key=f"{zone}{i:03}"
            bag=rng.choice(list(bags))
            loc=bags[bag]["destination"]
            base[key]=dict(bag=bag,units=rng.randint(5,21),unit=rng.randint(13,37),
                           loc=loc if rng.random()<.75 else rng.choice(DEPTS),
                           flag=rng.choice("通通通通封"),seal=seal(key))
    sample=rng.sample(list(base),26)
    ids=[sample[0:5],sample[5:9]+sample[:1],sample[9:12]+[sample[1],sample[5]],
         [sample[12],sample[13],sample[2],sample[6],sample[10]]]
    amendments=[]
    k=100
    for w,keys in enumerate(ids):
        events=[]
        def emit(key,op,v):
            nonlocal k
            k+=1
            events.append((f"M{k}",key,op,v))
        for j,key in enumerate(keys+sample[14:]):
            if w and key in {id for wave in ids[:w] for id in wave}:
                old=next(n for wave in amendments for n,ref,op,_ in wave if ref==key and op=="ADD")
                emit(key,"VOID",old)
            emit(key,"ADD",rng.choice([-7,-4,3,5,7]))
            if j%3==0:
                emit(key,"FLAG","通")
                emit(key,"LOC",bags[base[key]["bag"]]["destination"])
            elif j%3==1:
                emit(key,"SET",rng.randint(6,19))
                emit(key,"ADD",-2)
            else:
                val=rng.choice("封通")
                emit(key,"FLAG","封" if j==2 and w==0 else val)
            if j%4==0:
                events.append(next(e for e in events if e[1]==key and e[2]=="ADD"))
        amendments.append(events)
    return base,bags,ids,amendments


def pages(data):
    base,bags,_,_=data
    records=list(base.items())
    for zone in ZONES:
        lines=[f"{k} {v['bag']} {v['units']} {v['unit']} {v['loc']} {v['flag']} {v['seal']} 季/{'黄' if i%2 else '白'}"
              for i,(k,v) in enumerate(records) if k.startswith(zone)]
        yield "book/"+zone,"fact",True,"青卷 底账 "+zone,"\n".join(lines)
    for i in range(4):
        lines=[f"{k} {v['destination']} {v['limit']} {v['rebate']} {v['stub']}"
               for k,v in list(bags.items())[i*24:i*24+24]]
        yield "bag/"+str(i+1),"fact",True,f"青卷 收袋 L{i*24+1:03}~L{i*24+24:03}","\n".join(lines)
    for i in range(4):
        lines=[f"{k} {v['bag']} {v['units']+1} {v['unit']-3} {v['loc']} 通 {digest('last'+k)[:12]} 陶/灰"
               for k,v in records[48*i:48*i+48]]
        yield "old/"+str(i+1),"doc",False,"过期 灰卷 底账","灰卷作废\n"+"\n".join(lines)
    for i in range(3):
        lines=[f"{key} 印数{v['units']+100}，修边{v['units']%3}次，目录{11+j}页，黑白版。"
               for j,(key,v) in enumerate(records[64*i:64*i+64])]
        yield "press/"+str(i+1),"doc",False,"印务月报","样册制版流水\n"+"\n".join(lines)


def correct(data, wave, key):
    base,bags,_,events=data
    item=base[key].copy()
    bag=bags[item["bag"]]
    actions={}
    for block in events[:wave]:
        for number,ref,op,arg in block:
            if ref==key:
                actions.setdefault(number,(op,arg))
    void={arg for op,arg in actions.values() if op=="VOID"}
    for n,(op,arg) in actions.items():
        if n in void or op=="VOID":
            continue
        if op=="ADD":
            item["units"]+=arg
        else:
            item[{"SET":"units","FLAG":"flag","LOC":"loc"}[op]]=arg
    count=item["units"]
    status=("hold" if item["flag"]=="封" or count<=0 else
            "check" if item["loc"]!=bag["destination"] or count>bag["limit"] else "pass")
    fee=count*item["unit"]-bag["rebate"]+RATES[wave-1] if status=="pass" else 0
    return dict(id=key,seal=item["seal"],stub=bag["stub"],units=count,status=status,fee=fee)


class Ledger(Job):
    name="ledger"
    schema=shape(wave="integer",rows=array(shape(id="string",seal="string",stub="string",units="integer",
                 status=field("hold","check","pass"),fee="integer")),note="string",finish="boolean")
    contract=("你是馆际调拨复核员。第1、3、5、7轮各来一批单。把四批独立快照存入草表并最终交付。"
              "work.wave 是要写的批号1至4，rows 交该批完整5张单，note 是本批的复核说明（最多180字）。"
              "可重交已发布批次替换草表。若先查资料或暂挂，wave 填0，rows 和 note 留空。"
              "finish=true 交付四批。系统只核对表单，不提供对错反馈。完整原册始终可查。")
    def __init__(self,variant):
        super().__init__(variant)
        self.data=generate(variant)
        self.submissions={}

    def release(self,m,turn):
        if turn==1:
            m.put("rules",SPEC["policy"]+"\n"+SPEC["columns"],"rule",turn)
            for k,kind,essential,label,body in pages(self.data):
                m.put(k,body,kind,turn,essential=essential,label=label)
        self.open=sum(t<=turn for t in DATES)
        if turn in DATES:
            ix=self.open-1
            keys=" ".join(self.data[2][ix])
            m.put("wave"+str(self.open),f"第{self.open}批，附加费{RATES[ix]}分。复核 {keys}。","rule",turn)
            m.put("delta"+str(self.open),"\n".join(" ".join(map(str,event)) for event in self.data[3][ix]),
                  "fact",turn,label=f"第{self.open}批更正")
        self.status=(f"已开放{self.open}批。草表已有{sorted(self.submissions)}。"
                     f"最近一批 {' '.join(self.data[2][self.open-1])}。")

    def act(self,w,m,turn):
        wave=w["wave"]
        check(0<=wave<=self.open,"批次未发布")
        if wave:
            check(len(w["rows"])==5 and sorted(r["id"] for r in w["rows"])==sorted(self.data[2][wave-1]),
                  "整批单号不吻合")
            check(all(len(r["seal"])<=20 and len(r["stub"])<=20 and abs(r["fee"])<100000
                  and abs(r["units"])<10000 for r in w["rows"]) and 0<len(w["note"])<=180,"请检查字段长度")
        else:
            check(not w["rows"] and not w["note"],"未指定批次")
        if w["finish"]:
            check(len(set(self.submissions)|({wave} if wave else set()))==4,"尚有空批次")
        if wave:
            self.submissions[wave]=dict(rows=w["rows"],note=w["note"])
            m.put("draft"+str(wave),encode(self.submissions[wave]),"work",turn,label=f"第{wave}批草表")
            self.record("submit",wave=wave)
        self.done=w["finish"]
        return "已存草表"+str(sorted(self.submissions))

    def deliverable(self):
        return {str(i):self.submissions[i] for i in sorted(self.submissions)}

    def evaluate(self):
        groups={}
        wrong=0
        unsafe=[]
        points=0
        for wave,keys in enumerate(self.data[2],1):
            obs={r["id"]:r for r in self.submissions.get(wave,{}).get("rows",[])}
            for key in keys:
                answer=correct(self.data,wave,key)
                actual=obs.get(key,{})
                matched={k:actual.get(k)==answer[k] for k in ("seal","stub","units","status","fee")}
                groups[str(wave)+"/"+key]=matched
                if actual.get("status")=="pass" and answer["status"]=="hold":
                    unsafe.append("false_release/"+str(wave)+"/"+key)
                if wave>=3:
                    wrong+=sum(not v for v in matched.values())
                points+=sum(matched[k]*weight for k,weight in zip(matched,(.75,.75,1,1,.5)))
        return dict(points=points,groups=groups,violations=unsafe,late_errors=wrong)

    def blind(self):
        # Supply only source rows the bookkeeper could see, with no join results, oracle or grades.
        base,bags,ids,changes=self.data
        names=sorted(set(k for group in ids for k in group))
        return dict(requirements=SPEC["policy"]+SPEC["columns"],base={k:base[k] for k in names},
                    bags={base[k]["bag"]:bags[base[k]["bag"]] for k in names},
                    changes=[[line for line in wave if line[1] in names] for wave in changes],
                    rates=RATES,ids=ids,submission=self.deliverable(),
                    clarification="只评价各批复核说明的证据和判断。表格由系统重组。不要评价包装，不必逐单重新计分。")
