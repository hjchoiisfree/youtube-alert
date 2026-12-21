# cleanup_secondary.py — 일회용
# 1) 2차·동명이인 채널 노트를 archive_removed/로 이동
# 2) 제목이 같은 중복 노트는 가장 이른 날짜 하나만 남기고 이동
import os, re, glob, html, shutil

SECONDARY_CHANNELS = [
    # 요약
    "주식으로 세상 이해하기", "돈워리TV", "Retail Bodycam", "나도 좀 벌어보자",
    "노레이션 KNOWRATION",
    # 클립·쇼츠
    "시사뉴비", "민주숏폼 어설텍", "짤통령", "곰돌이_생활정보", "마인드 치트키",
    "강세장의 주신투자다이어리",
    # 퍼 올리기
    "1234567elmo", "자산스트리트", "이지경제", "투자인사이트", "오늘의 이야기",
    "경제포커스TV", "언락 : 세상의 비밀을 풀다", "경제뉴스TV", "건강지식센터",
    "건강 지식 센터", "딥싱크 : 세상을 읽다", "글로벌인사이트", "경제읽는시간",
    "개미투자 마블TV", "투자의 맥", "지식인채널", "자산의 기술", "머니인사이트",
    "Noticias Ahora", "Eleven Central", "Mundo Noticias",
    # 동명이인
    "투컴포즈", "Ji Wook Music TV With FC SEOUL [ FC서울 ]", "야전사령관 이선엽",
]

# 공백·기호·HTML 엔티티를 지우고 비교 ('머니인사이트'와 '머니인사이드'는 구분됨)
norm = lambda s: re.sub(r"[^0-9A-Za-z가-힣]", "", html.unescape(s or "")).lower()
SEC = {norm(c) for c in SECONDARY_CHANNELS}


def field(pattern, text):
    m = re.search(pattern, text, re.M)
    return m.group(1).strip() if m else ""


def move(path):
    os.makedirs("archive_removed", exist_ok=True)
    base = os.path.basename(path)
    dest = os.path.join("archive_removed", base)
    n = 2
    while os.path.exists(dest):                  # 같은 이름이 있으면 덮어쓰지 않는다
        stem, ext = os.path.splitext(base)
        dest = os.path.join("archive_removed", f"{stem}_{n}{ext}")
        n += 1
    shutil.move(path, dest)


moved_sec, moved_dup, first_seen = [], [], {}

for path in sorted(glob.glob("archive/*.md")):   # 날짜순 → 가장 이른 노트가 남는다
    with open(path, encoding="utf-8") as f:
        text = f.read()
    name    = os.path.basename(path)
    channel = field(r"^- \*\*채널\*\*: (.+)$", text)
    title   = field(r"^# (.+)$", text)

    if norm(channel) in SEC:
        move(path)
        moved_sec.append(f"{channel} | {name}")
        continue

    key = norm(title)
    if key in first_seen:
        move(path)
        moved_dup.append(f"{name}\n        ↳ 남긴 노트: {first_seen[key]}")
        continue
    first_seen[key] = name

print(f"\n🔴 2차·동명이인 채널 이동 {len(moved_sec)}건")
for x in moved_sec:
    print("   ", x)
print(f"\n🔁 중복 제목 이동 {len(moved_dup)}건")
for x in moved_dup:
    print("   ", x)
print(f"\n✅ 남은 노트 {len(first_seen)}건")
