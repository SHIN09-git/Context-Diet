"""Run with python -m diet from a source checkout."""
import argparse
from pathlib import Path
import secrets

from .common import BASE, OUT, RUNS


def main():
    parser = argparse.ArgumentParser(prog="python -m diet", description="Context Diet")
    sub = parser.add_subparsers(dest="cmd",required=True)
    sub.add_parser("prepare",help="校验固定版本，安装隔离的构建依赖")
    scan = sub.add_parser("scan",help="只读通用扫描，不执行目标仓库代码")
    scan.add_argument("path",type=Path)
    scan.add_argument("--out",type=Path,required=True)
    sub.add_parser("audit",help="扫描固定版本，解析 TS 字符串和工具 Schema")
    sub.add_parser("migrate",help="比较原版与补丁，跑专项回归、类型与构建")
    sub.add_parser("register",help="冻结新轮次，或校验已有预登记")
    sub.add_parser("smoke",help="离线测试对照，不调用模型")
    study = sub.add_parser("run",help="仅通过 ChatGPT 订阅执行预登记轮次")
    study.add_argument("--resume",action="store_true",help="只运行尚未创建目录的样本")
    report = sub.add_parser("report",help="校验本机日志与盲评输入，生成公开报告")
    report.add_argument("--out",type=Path,default=OUT)
    replay = sub.add_parser("replay",help="离线复算已发布评分卡")
    replay.add_argument("--out",type=Path,default=OUT)
    args = parser.parse_args()
    if args.cmd == "prepare":
        from .prepare import prepare
        prepare()
    elif args.cmd in ("audit","scan"):
        from .audit import scan
        if args.cmd=="audit":
            scan(BASE,OUT,novel=True)
        else:
            scan(args.path,args.out)
    elif args.cmd=="migrate":
        from .check import migrate
        migrate()
    elif args.cmd=="register":
        from .design import preregister
        preregister()
    elif args.cmd=="smoke":
        from .runner import smoke
        smoke(RUNS/"smoke"/secrets.token_hex(6))
    elif args.cmd=="run":
        from .runner import run
        run(args.resume)
    elif args.cmd in ("report","replay"):
        from .report import report
        report(args.cmd=="replay",args.out)


if __name__=="__main__":
    main()
