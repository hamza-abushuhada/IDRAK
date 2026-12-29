"""Tables for BASELINE.md and the final report from the files in out/. usage: report.py reads <json,json> | web <json>"""
import json
import sys

import common as C

sys.stdout.reconfigure(encoding="utf-8")


def reads(names):
    rows = {}
    for n in names:
        rows |= json.loads((C.OUT / n).read_text())
    print("| Read | First p50 ms | First max | Repeat p50 | Repeat p95 | Repeat p99 | KB |\n|---|---:|---:|---:|---:|---:|---:|")
    for k, o in rows.items():
        if "kb" in o:
            print(f"| `{k}` | {o['cold_p50']:.0f} | {o['cold_max']:.0f} | {o['warm_p50']:.0f} | {o['warm_p95']:.0f} | {o['warm_p99']:.0f} | {o['kb']:.1f} |")


def web(names):
    for n in names:
        print("| Page | Score | FCP ms | LCP ms | TBT ms | CLS | TTFB ms | Requests | JS KB | CSS KB | Fonts KB | All KB | Blocking | Main thread ms |\n|---|" + "---:|" * 13)
        for k, m in json.loads((C.OUT / n).read_text()).items():
            print(f"| `{k}` | {m['score']:.0f} | {m['fcp']:.0f} | {m['lcp']:.0f} | {m['tbt']:.0f} | {m['cls']:.3f} | {m['ttfb']:.0f} | {m['requests']} | {m['js']:.0f} | {m['css']:.0f} | {m['font']:.0f} | {m['all']:.0f} | {m['blocking']} | {m['main']:.0f} |")
        print()


{"reads": reads, "web": web}[sys.argv[1]](sys.argv[2].split(","))
