# recheck_channel.py — 일회용 오탐 정리 스크립트
#
# 하는 일:
#   - CONFIRMED_BAD에 적힌 영상: 오탐으로 확정해 바로 정리
#   - 온로드 인사이트의 나머지 노트: 저장된 자막으로 출연 여부를 다시 판정
#       NO     → archive_removed/로 이동 + verdicts.json 미출연 처리
#       YES    → 그대로 유지
#       그 외  → 건드리지 않고 '확인 필요' 목록에만 출력
#   - channels.json / seen_ids.txt 는 건드리지 않는다
#
# 필요: checker.py에 verify_speaker_in_transcript가 있어야 함, GEMINI_API_KEY 환경변수

import os, re, glob, shutil, time

# checker.py는 import 시 이 값들을 읽는다. 재검증에는 Gemini 키만 실제로 쓴다.
for k in ("YOUTUBE_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
    os.environ.setdefault(k, "unused")
import checker

TARGET_CHANNEL = ""   # 빈 값 = 아카이브의 모든 노트를 재검증
CONFIRMED_BAD = {
    "N7XXP3QCkjg", "J0hBZ9Z-iEw", "jFfyg4eiqjA", "L_JY0YWNjrU",
    "vbMpus11mrU", "sW1oiXRrTqY", "pWvYv9DbkRs", "EAm5pzPdpDg",
    "SHghe65VQMo",   # 12.15 온로드 인사이트 (김선형의 헤세드경제)
}
norm = lambda s: re.sub(r"\s+", "", s or "")


def field(pattern, text):
    m = re.search(pattern, text, re.M)
    return m.group(1).strip() if m else ""


def transcript_of(text):
    """아카이브 노트의 '원문 자막' 접기 블록에서 자막을 꺼낸다."""
    m = re.search(r"원문 자막.*?```\n(.*?)\n```", text, re.S)
    return m.group(1) if m else ""


os.makedirs("archive_removed", exist_ok=True)
moved, kept, review = [], [], []

for path in sorted(glob.glob("archive/*.md")):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    name    = os.path.basename(path)
    title   = field(r"^# (.+)$", text)
    channel = field(r"^- \*\*채널\*\*: (.+)$", text)
    vid     = field(r"watch\?v=([\w-]{11})", text)

    if vid not in CONFIRMED_BAD and TARGET_CHANNEL not in norm(channel):
        continue

    if vid in CONFIRMED_BAD:
        verdict = "NO"
    else:
        tr = transcript_of(text)
        verdict = checker.verify_speaker_in_transcript(title, tr) if tr else None
        time.sleep(4)                         # rate limit 여유

    if verdict == "NO":
        shutil.move(path, os.path.join("archive_removed", name))
        checker.save_verdict(vid, False)
        checker.save_verdict(f"t:{vid}", False)
        moved.append(name)
    elif verdict == "YES":
        checker.save_verdict(f"t:{vid}", True)
        kept.append(name)
    else:                                     # UNSURE 또는 판정 실패
        review.append(f"{name}  https://www.youtube.com/watch?v={vid}")

# 아카이브에 없던 확정 오탐도 캐시는 고쳐 둔다
for vid in CONFIRMED_BAD:
    checker.save_verdict(vid, False)
    checker.save_verdict(f"t:{vid}", False)

print(f"\n🗑 이동(미출연) {len(moved)}건")
for x in moved:
    print("   ", x)
print(f"\n✅ 유지(출연 확인) {len(kept)}건")
for x in kept:
    print("   ", x)
print(f"\n❓ 직접 확인 필요 {len(review)}건")
for x in review:
    print("   ", x)
