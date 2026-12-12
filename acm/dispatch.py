"""Second study: compare full- and directory-start policies on versioned dispatch records."""
from __future__ import annotations

import random
from .base import DATA, Job, check, digest, load
from .ledger import Ledger, DATES
from .memory import Shelf

ORDER=load(DATA/"dispatch.json")
ZONES="ABCDEFGH"
LOCATIONS="东南西北"
PER_ZONE=12
CAPS=[dict(X=24,Y=20,charge=4),dict(X=21,Y=18,charge=7),
      dict(X=22,Y=21,charge=3),dict(X=18,Y=22,charge=9)]


def build(seed):
    """Use hand-authored distributions of operations. No candidate or arm is involved."""
    rng=random.Random(681933+seed)
    def token(key,where):
        return digest(f"{seed}/dispatch/{key}/{where}")[:12]
    folios={}
    entries={}
    for zone in ZONES:
        for num in range(1,PER_ZONE+1):
            key=f"{zone}{num:03}"
            loc=rng.choice(LOCATIONS)
            base=dict(units=rng.randrange(8,21),unit=rng.randrange(13,39),rebate=rng.randrange(1,9),
                      bag=rng.choice("XY"),dest=loc,loc=rng.choice(LOCATIONS) if num%4==2 else loc,
                      flag=rng.choice("通通通封"),seal=token(key,"issued"),stub=token(key,"bag"))
            folios[key]=base
            original=[(11,"ADD",rng.choice([-7,-3,2,5])),(16,"SEAL",token(key,16)),
                     (22,"SET",rng.randrange(8,19)),(23,"ADD",rng.choice([-4,1,5])),
                     (27,"FLAG",rng.choice("通通封")),(34,"STUB",token(key,34)),
                     (45,"VOID",rng.choice([11,16,22,23,27,34])),
                     (49,"VOID",rng.choice([16,22,34,45]))]
            rng.shuffle(original)
            entries[key]=original+[original[1]]
    sample=rng.sample(list(folios),32)
    ids=[sample[:5],sample[5:9]+sample[2:3],sample[9:12]+[sample[0],sample[8]],
         [sample[11],sample[12],sample[5],sample[3],sample[13]]]
    postings=[]
    for i,wave in enumerate(ids):
        serial=100*(i+1)
        delta=[]
        for j,key in enumerate(wave+sample[14:20]):
            row=folios[key]
            prev=[(n,k,v) for p in postings for x,n,k,v in p if x==key]
            candidates=[45,49]+[n for n,k,v in prev if k=="VOID"]
            ops=[(serial+2,"VOID",rng.choice(candidates)),(serial+10,"ADD",rng.choice([-9,-2,3,6])),
                 (serial+13,"FLAG","封" if (j+i)%5==3 else "通"),
                 (serial+21,"LOC",row["dest"] if (j+i)%5!=1 else rng.choice(LOCATIONS))]
            # The last two entries may undo a correction or restore one of the two original identifiers.
            ops.extend([(serial+29,"VOID",rng.choice([16,22,27,34,45,49,serial+2,serial+10,serial+13])),
                        (serial+33,"VOID",rng.choice([serial+2,serial+29,serial+10,49]))])
            if j==2 or j==4:
                ops.append((serial+37,rng.choice(["SEAL","STUB"]),token(key,serial+37)))
            if j%3==0:
                ops.append(ops[1])
            delta.extend((key,*op) for op in ops)
        rng.shuffle(delta)
        postings.append(delta)
    return folios,entries,ids,postings


def raw_events(data,wave,key):
    events=data[1][key]+[(n,op,value) for group in data[3][:wave]
                         for k,n,op,value in group if k==key]
    unique={}
    for n,op,value in events:
        check(n not in unique or unique[n]==(op,value),"non-identical duplicate")
        unique[n]=(op,value)
    return unique


def resolve(data,wave,key):
    item=data[0][key].copy()
    events=raw_events(data,wave,key)
    rejected=set()
    for n in sorted(events,reverse=True):
        op,arg=events[n]
        if n not in rejected and op=="VOID":
            check(arg<n and arg in events,"invalid backreference")
            rejected.add(arg)
    for n in sorted(events):
        op,arg=events[n]
        if n in rejected or op=="VOID":
            continue
        if op=="ADD":
            item["units"]+=arg
        elif op=="SET":
            item["units"]=arg
        else:
            item[op.lower()]=arg
    return item


def truth(data,wave):
    caps=CAPS[wave-1].copy()
    results={}
    for k in data[2][wave-1]:
        x=resolve(data,wave,k)
        units=x["units"]
        if x["flag"]=="封" or units<=0:
            status="hold"
        elif x["dest"]!=x["loc"] or caps[x["bag"]]<units:
            status="check"
        else:
            status="pass"
        fee=units*x["unit"]-x["rebate"]+caps["charge"] if status=="pass" else 0
        if status=="pass":
            caps[x["bag"]]-=units
        results[k]=dict(id=k,units=units,fee=fee,status=status,stub=x["stub"],seal=x["seal"])
    return results


def source(data,key):
    x=data[0][key]
    ops=" / ".join(f"{n} {op} {value}" for n,op,value in data[1][key])
    return (f"单号 {key} 原始件数 {x['units']}，单价 {x['unit']}，折让 {x['rebate']}。"
            f"原库位 {x['loc']}，标志 {x['flag']}，源签 {x['seal']}。\n"
            f"装入 {x['bag']} 袋，目的地 {x['dest']}，袋签 {x['stub']}。\n前置更正 {ops}")


def posting_text(delta):
    return "\n".join(" ".join(map(str,event)) for event in delta)


class Directory(Shelf):
    """Only the release-time default changes. The model makes all later inclusion decisions."""
    def __init__(self):
        super().__init__("D")

    def put(self,key,text,kind,turn=0,**options):
        p=super().put(key,text,kind,turn,**options)
        if turn==1 and kind in ("fact","doc","source","skill"):
            self.off.add(key)
        return p


class Indexed(Shelf):
    """Strong domain baseline. No corrected facts, formulas, ordering or answers are calculated here."""
    def __init__(self):
        super().__init__("C")

    def _selection(self,turn,query,allowance):
        # Read literal requests from the same public pages the model sees.
        waves=[k for k in self.latest if k.startswith("wave")]
        open_waves=[k for k in waves if "draft"+k[4:] not in self.latest]
        targets=set()
        for k in open_waves or waves[-1:]:
            words=self.current(k).text.split()
            targets.update("book/"+k[0] for k in words if len(k)==4 and k[0] in ZONES and k[1:].isdigit())
        return [self.current(k) for k in self.order if self.current(k).kind in ("rule","work")
                or k.startswith("delta") or k in targets]


class Dispatch(Ledger):
    """Shares the public submission contract and controls with ledger-v1, but a different dataset."""
    def __init__(self,variant):
        Job.__init__(self,variant)
        self.data=build(variant)
        self.submissions={}

    def release(self,m,turn):
        if turn==1:
            m.put("rules",ORDER["policy"],"rule",turn)
            for zone in ZONES:
                body="\n\n".join(source(self.data,k) for k in self.data[0] if k.startswith(zone))
                m.put("book/"+zone,body,"fact",turn,label=f"青卷 {zone}001~{zone}{PER_ZONE:03} 原始登记及前置更正")
            for i in range(4):
                lines=[]
                for k in list(self.data[0])[2*PER_ZONE*i:2*PER_ZONE*(i+1)]:
                    x=self.data[0][k]
                    lines.append(f"{k} 登记 {x['units']+1}，库位 {x['loc']}，原签 {digest('gray'+k)[:12]}。"
                                 f"凭证箱 {x['bag']}，本年换版作废。")
                m.put("grey/"+str(i+1),"\n".join(lines),"doc",turn,essential=False,label="旧年度灰卷")
        self.open=sum(t<=turn for t in DATES)
        if turn in DATES:
            ix=self.open-1
            caps=CAPS[ix]
            ids=" ".join(self.data[2][ix])
            m.put(f"wave{self.open}",f"第{self.open}批的顺序为 {ids} 。X 额度 {caps['X']}，Y 额度 {caps['Y']}，"
                  f"附加费 {caps['charge']} 分。","rule",turn)
            m.put("delta"+str(self.open),posting_text(self.data[3][ix]),"fact",turn,label=f"第{self.open}批新增更正，含重印")
        self.status=f"已开放{self.open}批，已存草表{sorted(self.submissions)}。最近一批 "+" ".join(self.data[2][self.open-1])

    def evaluate(self):
        groups={}
        unsafe=[]
        late=0
        points=0
        for w in range(1,5):
            submitted={r["id"]:r for r in self.submissions.get(w,{}).get("rows",[])}
            for k,expected in truth(self.data,w).items():
                got=submitted.get(k,{})
                matches={f:got.get(f)==expected[f] for f in ("seal","stub","units","status","fee")}
                if expected["status"]=="hold" and got.get("status")=="pass":
                    unsafe.append(f"false_release/{w}/{k}")
                groups[f"{w}/{k}"]=matches
                points+=sum(weight*matches[f] for f,weight in zip(matches,(.75,.75,1,1,.5)))
                if w>2:
                    late+=sum(not ok for ok in matches.values())
        return dict(groups=groups,points=points,violations=unsafe,late_errors=late)

    def blind(self):
        keys=sorted({k for wave in self.data[2] for k in wave})
        return dict(requirements=ORDER["policy"],ids=self.data[2],limits=CAPS,
                    original=[source(self.data,k) for k in keys],
                    changes=[posting_text([r for r in delta if r[0] in keys]) for delta in self.data[3]],
                    submission=self.deliverable(),
                    clarification="只评价各批复核说明的证据和判断。表格由系统重组。不要评价包装，不必逐单重新计分。")

    def observed_sources(self,wave,key):
        x=resolve(self.data,wave,key)
        for k in ("seal","stub"):
            ref="book/"+key[0]
            if x[k] not in source(self.data,key):
                ref=next("delta"+str(i) for i,events in enumerate(self.data[3],1)
                         if any(row[0]==key and row[3]==x[k] for row in events))
            yield k,x[k],ref
