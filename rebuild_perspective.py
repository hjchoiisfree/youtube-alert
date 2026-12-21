# rebuild_perspective.py — 일회용
import os, re, glob, html, time, shutil, unicodedata

for k in ("YOUTUBE_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
    os.environ.setdefault(k, "unused")
import checker

BATCH = 12   # 한 번에 반영할 노트 수

nfc = lambda s: unicodedata.normalize("NFC", s or "")


def field(pattern, text):
    m = re.search(pattern, text, re.M)
    return m.group(1).strip() if m else ""


# ── 1) 정규화 버그로 잘못 옮겨진 노트 복구 ─────────────
RESTORE_KEYWORDS = ["만년 대리", "쏠림"]
for path in glob.glob("archive_removed/*.md"):
    base = nfc(os.path.basename(path))
    if not base.startswith(("2026-05-27_", "2026-05-29_")):
        continue
    with open(path, encoding="utf-8") as f:
        title = nfc(html.unescape(field(r"^# (.+)$", f.read())))
    if any(k in title for k in RESTORE_KEYWORDS):
        shutil.move(path, os.path.join("archive", os.path.basename(path)))
        print(f"[복구] {title}")

# ── 2) 원본 노트 수집 (날짜순) ─────────────────────────
notes = []
for path in glob.glob("archive/*.md"):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"\n---\n(.*)\n---\n\s*<details>", text, re.S)
    if not m:
        print(f"[건너뜀: 요약 없음] {os.path.basename(path)}")
        continue
    title    = nfc(html.unescape(field(r"^# (.+)$", text)))
    date_str = field(r"^- \*\*업로드\*\*: (.+)$", text)
    tag_line = field(r"^- \*\*주제 태그\*\*: (.+)$", text)
    tags = [t.lstrip("#") for t in tag_line.split() if t != "#미분류"]
    notes.append((nfc(os.path.basename(path)), title, date_str, tags, m.group(1).strip()))
notes.sort(key=lambda n: n[0])               # 파일명 앞 날짜 기준
print(f"\n[수집] 노트 {len(notes)}건")

# ── 3) 기존 종합 백업 후 처음부터 재생성 ───────────────
pf = checker.PERSPECTIVE_FILE
if os.path.exists(pf):
    if not os.path.exists("관점_종합_backup.md"):   # 재실행 시 백업을 덮어쓰지 않는다
        shutil.copy(pf, "관점_종합_backup.md")
    os.remove(pf)

for i in range(0, len(notes), BATCH):
    batch = notes[i:i + BATCH]
    items = [(t, d, tg, s) for _, t, d, tg, s in batch]
    for attempt in range(3):
        if checker.update_perspective(items):
            break
        print(f"[재시도] {attempt + 1}/3 — 30초 대기")
        time.sleep(30)
    else:
        raise SystemExit("[중단] 갱신 실패. 잠시 후 다시 실행하면 처음부터 새로 만듭니다.")
    print(f"[진행] {min(i + BATCH, len(notes))}/{len(notes)}  "
          f"({batch[0][2][:13]} ~ {batch[-1][2][:13]})")
    time.sleep(5)

print("\n===== 완성된 관점_종합 =====\n")
with open(pf, encoding="utf-8") as f:
    print(f.read())
