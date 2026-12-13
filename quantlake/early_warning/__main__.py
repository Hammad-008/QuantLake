import argparse
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description="QuantLake five-coin early-warning experiment")
    parser.add_argument("--snapshot",required=True,type=Path,help="Existing published insights.duckdb")
    parser.add_argument("--output",required=True,type=Path,help="Directory for resumable research runs")
    parser.add_argument("--folds",type=int,default=1)
    parser.add_argument("--seeds",type=int,nargs="+",default=[42])
    parser.add_argument("--epochs",type=int,default=30)
    parser.add_argument("--device",choices=["auto","cpu","cuda"],default="auto")
    parser.add_argument("--test-start",help="UTC date of the first test fold; defaults to the snapshot test start")
    args = parser.parse_args(argv)
    from .study import run_study
    run_study(**vars(args))


if __name__=="__main__":
    main()
