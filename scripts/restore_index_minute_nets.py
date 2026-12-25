"""Build audited per-index minute net data from saved Eastmoney pair responses.

Run from a checkout. Keep the inputs, published packets and staging directory
separate. No network calls and no writes to the live data directory.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"deploy/tencent-preview")]
import order_flows as flow
from index_order_minutes import PAIRS, attach, integer, parse, recover


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day")
    parser.add_argument("inputs",type=Path)
    parser.add_argument("published",type=Path)
    parser.add_argument("staging",type=Path)
    args = parser.parse_args()
    if args.staging.resolve() in (args.inputs.resolve(),args.published.resolve()):
        parser.error("choose a separate staging folder")
    def fetch(a,b):
        return json.loads((args.inputs/f"{a}-{b}.json").read_bytes())
    def read(key):
        return json.loads((args.published/f"index-orders-{key}.json").read_bytes())
    result = recover(args.day,fetch,read)
    args.staging.mkdir(parents=True,exist_ok=True)
    for key,packet in result.items():
        path = args.staging/f"index-orders-{key}.json"
        flow.publish(path,packet)
        points = packet["minute_net"]["points"]
        print(key,packet["date"],len(points),"minutes",points[0][0],points[-1][0],"max end difference",
              max(abs(a-b) for a,b in zip(points[-1][1:],packet["history"][-1][1:6])))


if __name__=="__main__":
    main()
