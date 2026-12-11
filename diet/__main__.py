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
    sub.add_parser("verify",help="用固定源码重建 18 份公开提交与复评输入，不调用模型")
    sub.add_parser("check-patch",help="独立应用和检验最终建议补丁")
    sub.add_parser("review-register",help="校验复评登记及本机原始证据")
    sub.add_parser("review-replay",help="离线复算第二轮评分")
    sub.add_parser("compare",help="从两轮评分卡生成对照表与材料档案")
    sub.add_parser("review-report",help="从本机复评日志生成第二轮结果")
    review = sub.add_parser("review-run",help="在原始证据齐备时执行注册的 18 次复评")
    review.add_argument("--resume",action="store_true")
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
    elif args.cmd=="verify":
        from .verify import verify
        verify()
    elif args.cmd=="check-patch":
        from .verify import check_patch
        check_patch()
    elif args.cmd=="compare":
        from .verify import paired_report
        paired_report()
    elif args.cmd.startswith("review-"):
        from .review import freeze, publish, run_review
        if args.cmd=="review-register":
            freeze()
        elif args.cmd=="review-run":
            run_review(args.resume)
        else:
            publish(args.cmd=="review-replay")
    elif args.cmd in ("report","replay"):
        from .report import report
        report(args.cmd=="replay",args.out)


if __name__=="__main__":
    main()
