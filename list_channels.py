# list_channels.py — 읽기 전용. 아카이브 노트를 채널별로 묶어 보여준다.
import re, glob
from collections import defaultdict


def field(pattern, text):
    m = re.search(pattern, text, re.M)
    return m.group(1).strip() if m else ""


groups = defaultdict(list)
for path in sorted(glob.glob("archive/*.md")):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    channel = field(r"^- \*\*채널\*\*: (.+)$", text) or "(채널 없음)"
    groups[channel].append(field(r"^# (.+)$", text))

print(f"채널 {len(groups)}개 / 노트 {sum(len(v) for v in groups.values())}건")
for ch, titles in sorted(groups.items(), key=lambda x: -len(x[1])):
    print(f"\n■ {ch}  ({len(titles)}건)")
    for t in titles[:3]:
        print(f"    - {t[:70]}")
