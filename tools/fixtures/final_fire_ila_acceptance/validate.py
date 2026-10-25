"""Reproduce synthetic Fire ILA acceptance through the production pathway, offline."""
from pathlib import Path
import argparse
import subprocess
import sys

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--word",action="store_true",help="Also export DOCX using installed Microsoft Word and compare PDF text")
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[3]
    command=[sys.executable,str(root/"tools/run_validation.py"),"--tier","full",
        "--suite","test_final_fire_ila_acceptance","--collect-final-fire-acceptance","--timeout","600"]
    result=subprocess.run(command,cwd=root)
    if result.returncode:
        return result.returncode
    command=[sys.executable,str(root/"tools/package_final_fire_acceptance.py")]
    if args.word:
        command.append("--word")
    return subprocess.run(command,cwd=root).returncode

if __name__=="__main__":
    raise SystemExit(main())
