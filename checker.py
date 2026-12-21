import os
import re
import json
import html
import time
import traceback
import unicodedata
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))  # 한국 시간 (GitHub Actions 러너는 UTC라서 명시 필요)

# 백업용 라이브러리 (Supadata 실패 시 시도). 없어도 동작하도록 방어.
try:
    from youtube_transcript_api import YouTubeTranscriptApi
    _HAS_YTAPI = True
except Exception:
    _HAS_YTAPI = False

YOUTUBE_API_KEY  = os.environ["YOUTUBE_API_KEY"]
TELEGRAM_TOKEN   = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_API_KEY   = os.environ["GEMINI_API_KEY"]
# Supadata 키는 없을 수도 있으니 get으로 (없으면 백업 방식만 시도)
SUPADATA_API_KEY = os.environ.get("SUPADATA_API_KEY", "")

import usage_tracker

SEEN_FILE = "seen_ids.txt"
ARCHIVE_DIR = "archive"
KEYWORD = "이선엽"

# 표기 흔들림·오타 대응. 실제로 채널 설명란에 '이선혁'으로 잘못 적힌 사례가 있었다.
# 새 오타를 발견하면 여기에 추가한다.
# ※ 제목 자동 통과에는 쓰지 않는다. '이선혁'은 실존하는 다른 사람일 수 있다.
KEYWORD_VARIANTS = ["이선엽", "이선혁", "이 선엽", "이선 엽"]


def nfc(text):
    """맥에서 올린 제목은 한글 자모가 분리된(NFD) 형태로 오는 경우가 있다.
    그대로 두면 '이선엽' 키워드 비교와 제목 중복 비교가 모두 깨진다."""
    return unicodedata.normalize("NFC", text or "")


def norm_key(text):
    """비교용 키: NFC 정규화 → HTML 엔티티 해제 → 한글·영문·숫자만 남김."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", html.unescape(nfc(text))).lower()


# 원본 방송이 아닌 채널: 요약·낭독, 클립·쇼츠 편집, 퍼 올리기, 동명이인.
# 이 채널의 영상은 수집·학습·후보 등록을 모두 하지 않는다.
# (2026-12 아카이브 전수 점검에서 확인. 새로 발견하면 여기에 추가한다)
SECONDARY_CHANNELS = [
    # 요약·낭독
    "주식으로 세상 이해하기", "돈워리TV", "Retail Bodycam", "나도 좀 벌어보자",
    "노레이션 KNOWRATION",
    # 클립·쇼츠 편집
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
SECONDARY_KEYS = {norm_key(c) for c in SECONDARY_CHANNELS}


def is_secondary_channel(channel_name):
    return bool(channel_name) and norm_key(channel_name) in SECONDARY_KEYS


# 자동 학습된 출연 채널 목록 (git에 커밋되어 실행 간 유지된다)
CHANNELS_FILE = "channels.json"
# 후보 채널: 설명란에 이름이 등장했으나 아직 출연 확정이 안 된 채널.
# RSS(쿼터 0)로만 감시하므로 오탐 비용이 사실상 없다.
# 이것이 없으면 '놓친 채널은 영원히 놓친다'는 자기강화 사각지대가 생긴다.
CANDIDATE_FILE = "candidates.json"
CANDIDATE_PROMOTE_HITS = 2   # 이름이 이만큼 등장하면 정식 채널로 승격
# 필터에서 걸러진 영상 기록 (Gemini 오판 사후 검증용)
REJECTED_LOG = "rejected.log"
# 마지막 놓침 점검 실행일
AUDIT_FILE = "last_audit.txt"
# 출연검증 결과 캐시 (git 커밋되어 실행 간 유지)
# 같은 영상을 매 실행마다 Gemini에 다시 묻는 낭비를 막는다.
# 이것이 없으면 800건 규모에서 rate limit이 반드시 터진다.
# 키 형식: "<videoId>" = 설명란 단계 판정, "t:<videoId>" = 자막 단계 판정
VERDICT_FILE = "verdicts.json"
# 미출연 판정의 유효기간. 오판이 영구 박제되는 것을 막는다.
# True 판정은 만료시키지 않는다 (한 번 출연이면 계속 출연이다).
VERDICT_FALSE_TTL_DAYS = 14
# 자막 확보 실패 영상의 재시도 횟수 (git 커밋되어 실행 간 유지)
# 자동 자막은 업로드 직후 안 붙는 경우가 많아, 한 번 실패했다고 버리면 안 된다.
TRANSCRIPT_RETRY_FILE = "transcript_retry.json"
TRANSCRIPT_MAX_RETRIES = 3   # 하루 1회 실행이므로 사실상 3일간 재시도
# 요약 실패(모델 과부하)는 대개 몇 분~몇 시간이면 풀린다.
# 실행이 하루 2~3회이므로 4회면 하루 반 정도 재시도하는 셈이다.
SUMMARY_MAX_RETRIES = 4
# 자막 기반 출연 확인이 API 오류로 실패했을 때의 재시도 횟수
VERIFY_MAX_RETRIES = 3

# 놓침 점검 주기(일)와 조회 범위(일)
AUDIT_INTERVAL_DAYS = 7
AUDIT_LOOKBACK_DAYS = 30

# 길이·자막 필터로 버려진 영상도 텔레그램으로 알릴지 여부
NOTIFY_SKIPS = False


def _has_keyword(text):
    """키워드 변형 중 하나라도 포함되면 True."""
    if not text:
        return False
    text = nfc(text)
    return any(k in text for k in KEYWORD_VARIANTS)


# 설명란의 광고·상용구 줄을 식별하는 표지들.
# 이런 줄에만 이름이 있으면 출연이 아니라 홍보 문구다.
AD_MARKERS = (
    "http://", "https://", "👉", "문의", "구독", "할인", "이벤트", "신청",
    "쿠폰", "고객센터", "편성표", "앱 설치", "바로가기", "클래스", "서비스",
)


def looks_like_boilerplate(description):
    """키워드가 광고·상용구 줄에만 등장하는지 판단한다.

    삼프로TV는 모든 영상 설명란에
      '🔥박병창&이선엽&김장열&이권희&장우진&박명석을 지금 만나보세요!'
    같은 구독 서비스 광고를 넣는다. 그래서 이선엽이 출연하지 않는 영상도
    전부 Gemini 출연검증으로 넘어가 호출을 낭비하고 429를 유발한다.
    하루 수십 건을 올리는 채널이라 비용이 그대로 누적된다.

    판정은 보수적으로 한다. 키워드가 등장하는 줄 중 하나라도 광고로
    보이지 않으면 False를 돌려 Gemini에게 맡긴다.
    (놓치는 것보다 한 번 더 묻는 쪽이 낫다.)
    """
    lines = [ln.strip() for ln in description.split("\n") if _has_keyword(ln)]
    if not lines:
        return False

    for line in lines:
        has_marker = any(m in line for m in AD_MARKERS)
        # 'A&B&C' 처럼 이름을 나열한 홍보 문구도 상용구로 본다
        is_name_list = line.count("&") >= 2
        if not (has_marker or is_name_list):
            return False   # 광고가 아닌 줄이 있다 → 판정 보류

    return True

# 요약에 넣을 자막 최대 길이 (토큰/비용 절약)
MAX_TRANSCRIPT_CHARS = 20000
# 아카이브에 원문 자막을 접어서 저장할 때 최대 길이
MAX_ARCHIVE_TRANSCRIPT = 40000

# 주제 태그 자동 분류용 키워드 사전
TOPIC_KEYWORDS = {
    "금리": ["금리", "기준금리", "연준", "fomc", "인상", "인하"],
    "환율": ["환율", "달러", "원화", "엔화", "위안"],
    "반도체": ["반도체", "hbm", "삼성전자", "sk하이닉스", "엔비디아", "ai칩"],
    "부동산": ["부동산", "아파트", "전세", "pf", "프로젝트파이낸싱"],
    "증시전망": ["코스피", "코스닥", "나스닥", "s&p", "폭락", "조정", "상승장", "하락장"],
    "채권": ["채권", "국채", "스프레드", "장단기"],
    "인플레이션": ["인플레이션", "물가", "cpi", "스태그플레이션"],
    "정책": ["정부", "규제", "정책", "감세", "재정"],
}


def get_seen_ids():
    if not os.path.exists(SEEN_FILE):
        return set()
    with open(SEEN_FILE, "r") as f:
        return set(line.strip() for line in f if line.strip())


def save_seen_id(vid_id):
    with open(SEEN_FILE, "a") as f:
        f.write(vid_id + "\n")


# 아카이브에 이미 있는 제목 (재업로드 감지용). 실행당 한 번만 읽는다.
_ARCHIVED_TITLE_KEYS = None


def archived_title_keys():
    """아카이브 노트 제목의 비교용 키 집합.

    같은 방송을 여러 채널이 다시 올리거나, 원본 채널이 몇 달 뒤 재게시하는
    일이 잦다. 이를 걸러내지 않으면 같은 내용이 새 날짜로 다시 요약되어
    관점_종합의 날짜가 왜곡된다(7월 영상이 12월 관점으로 보이는 식).
    """
    global _ARCHIVED_TITLE_KEYS
    if _ARCHIVED_TITLE_KEYS is None:
        keys = set()
        if os.path.isdir(ARCHIVE_DIR):
            for fn in os.listdir(ARCHIVE_DIR):
                if not fn.endswith(".md"):
                    continue
                try:
                    with open(os.path.join(ARCHIVE_DIR, fn), encoding="utf-8") as f:
                        first = f.readline()
                except Exception:
                    continue
                if first.startswith("# "):
                    k = norm_key(first[2:].strip())
                    if k:
                        keys.add(k)
        _ARCHIVED_TITLE_KEYS = keys
    return _ARCHIVED_TITLE_KEYS


# 검색 경로: search.list 는 색인 지연이 있어 넓게 잡는다.
# 좁히면 '어제 놓친 영상'이 창 밖으로 밀려 영구 누락된다. seen_ids 로 중복을 거른다.
LOOKBACK_DAYS = 14
# 채널 순회 경로: RSS가 1차라 페이지 비용이 낮아졌으므로 3일 → 7일로 넓힌다.
# 3일은 '금요일 밤에 놓치면 월요일엔 창 밖'이 되는 위험한 폭이었다.
CHANNEL_LOOKBACK_DAYS = 7
# 쿼터 보호용 최대 페이지 수 (1페이지=50개, 검색 1회당 쿼터 100 소모)
# 쿼리 수가 늘었으므로 쿼리당 페이지는 줄인다.
MAX_SEARCH_PAGES = 2

# 검색에 사용할 (쿼리, 정렬) 조합.
# 단일 쿼리로는 YouTube의 관련성 게이트에 걸려 결과가 임의로 잘린다.
# 특히 제목·tags에 이름이 없고 설명란에만 있는 영상이 누락된다.
# (실제 누락 사례: mynVdWBBU38 / 교양이를 부탁해 / 2026-08-19)
SEARCH_QUERIES = [
    ("이선엽",      "date"),
    ("이선엽",      "relevance"),   # date와 다른 결과 집합이 나온다
    ("AFW파트너스", "date"),        # 현 소속. 설명란에 거의 항상 등장한다
]


def search_youtube():
    """여러 쿼리·정렬로 검색해 합집합을 만든다.
    최근 LOOKBACK_DAYS일 이내 영상만, 쿼리당 최대 MAX_SEARCH_PAGES 페이지."""
    url = "https://www.googleapis.com/youtube/v3/search"
    published_after = (
        datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    all_items, seen_vids = [], set()

    for query, order in SEARCH_QUERIES:
        page_token = None
        for page in range(MAX_SEARCH_PAGES):
            params = {
                "part": "snippet",
                "q": query,
                "type": "video",
                "order": order,
                "maxResults": 50,
                "publishedAfter": published_after,
                "key": YOUTUBE_API_KEY,
            }
            if page_token:
                params["pageToken"] = page_token

            try:
                res = requests.get(url, params=params, timeout=30)
                data = res.json()
                # search 는 호출당 100유닛. 예외가 나도 호출은 이미 나갔을 수 있다.
                usage_tracker.youtube("search.list", 100, note=f"{query}:{order}")
            except Exception as e:
                print(f"[검색 오류] {query}/{order} {page+1}p: {type(e).__name__}")
                break

            if "error" in data:
                print(f"[검색 API 오류] {query}/{order}: "
                      f"{data['error'].get('message', '')[:80]}")
                break

            items = data.get("items", [])
            fresh = 0
            for it in items:
                vid = it.get("id", {}).get("videoId")
                if vid and vid not in seen_vids:
                    seen_vids.add(vid)
                    all_items.append(it)
                    fresh += 1
            print(f"[검색:{query}/{order}] {page+1}p {len(items)}건 (신규 {fresh})")

            page_token = data.get("nextPageToken")
            if not page_token or not items:
                break

    print(f"[검색 합계] {len(all_items)}건")
    return all_items


# 이선엽 대표가 자주 출연하는 채널 (채널ID: 표시명) — 수동 시드.
# 여기에 없어도 키워드 검색으로 한 번 잡히면 channels.json에 자동 학습된다.
CHANNELS = {
    "UCLv3v82YNNsa8EsxrcPMjGQ": "SBS 시사교양 라디오 - 시교라",
    "UC6kZpTl39-_SqfBrF1-N2oQ": "연합뉴스경제TV",
    "UCD0k4Kq7SJROxxV-9N5v8IA": "깨비증권 마블TV [KB증권]",
    "UCIUni4ScRp4mqPXsxy62L5w": "언더스탠딩 : 세상의 모든 지식",
    # ── 2026-08-20 추가 ────────────────────────────────────────
    # 보통 제목에 '(ft.이선엽 AFW파트너스 대표)'를 넣지만, 가끔 빼고
    # 설명란의 '컨트리뷰터' 표기로만 남긴다. 그 경우 검색으로 잡히지 않으므로
    # 반드시 채널 순회로 커버해야 한다.
    "UChY8VUjXv0aA7RF9hDQ0ISg": "교양이를 부탁해 (SBS)",
}

# 채널당 조회할 최대 페이지 수 (1페이지=50개).
# playlistItems는 호출당 쿼터 1이라 넉넉히 잡아도 부담이 없다.
# 정치·뉴스 클립을 하루 수십 개 올리는 채널은 2페이지로는 14일을 못 채운다.
MAX_CHANNEL_PAGES = 8


def load_channels():
    """수동 시드(CHANNELS) + 자동 학습분(channels.json)을 합쳐 반환.
    2차 채널은 예전에 학습됐더라도 제외한다."""
    learned = {}
    if os.path.exists(CHANNELS_FILE):
        try:
            with open(CHANNELS_FILE, encoding="utf-8") as f:
                data = json.load(f)
            learned = {cid: v.get("name", cid) for cid, v in data.items()}
        except Exception as e:
            print(f"[채널목록 로드 오류] {e}")

    merged = dict(CHANNELS)
    merged.update(learned)
    return {cid: name for cid, name in merged.items()
            if not is_secondary_channel(name)}


def learn_channel(channel_id, channel_name):
    """출연이 확인된 영상의 채널을 자동 학습 목록에 기록한다.
    이미 있으면 히트 수와 최근 출연일만 갱신한다."""
    if not channel_id or is_secondary_channel(channel_name):
        return

    data = {}
    if os.path.exists(CHANNELS_FILE):
        try:
            with open(CHANNELS_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}

    today = datetime.now(KST).strftime("%Y-%m-%d")
    if channel_id in data:
        data[channel_id]["hits"] = data[channel_id].get("hits", 0) + 1
        data[channel_id]["last_hit"] = today
    else:
        data[channel_id] = {
            "name": channel_name,
            "added": today,
            "last_hit": today,
            "hits": 1,
        }
        print(f"[채널 학습] 신규 등록: {channel_name} ({channel_id})")

    try:
        with open(CHANNELS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[채널목록 저장 오류] {e}")


def note_candidate_channel(channel_id, channel_name, vid_id):
    """설명란에 이름이 등장한 채널을 '후보'로 기록한다.

    Gemini가 NO를 냈든 판정 불가였든 상관없이 기록하는 것이 핵심이다.
    기존 learn_channel은 '필터를 통과한' 영상에서만 호출되는데,
    그러면 놓친 영상에서는 학습이 일어나지 않는다.
    채널 등록이 놓침을 막는 수단인데 놓치면 등록이 안 되는 순환이 생긴다.

    후보 채널은 RSS(쿼터 0)로만 감시하므로 오탐 비용이 사실상 없다.
    따라서 문턱을 과감히 낮춰도 된다.
    """
    if not channel_id or is_secondary_channel(channel_name):
        return

    data = {}
    if os.path.exists(CANDIDATE_FILE):
        try:
            with open(CANDIDATE_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}

    today = datetime.now(KST).strftime("%Y-%m-%d")
    entry = data.setdefault(
        channel_id, {"name": channel_name, "added": today, "seen": []}
    )
    entry["name"] = channel_name or entry.get("name", channel_id)
    if vid_id and vid_id not in entry["seen"]:
        entry["seen"].append(vid_id)
    entry["last_seen"] = today

    try:
        with open(CANDIDATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[후보채널 저장 오류] {e}")

    if len(entry["seen"]) >= CANDIDATE_PROMOTE_HITS:
        print(f"[채널 승격] {channel_name} (이름 등장 {len(entry['seen'])}회)")
        learn_channel(channel_id, channel_name)


def load_candidate_channels():
    """후보 채널 목록 {id: name}. RSS 전용으로만 순회한다."""
    if not os.path.exists(CANDIDATE_FILE):
        return {}
    try:
        with open(CANDIDATE_FILE, encoding="utf-8") as f:
            return {cid: v.get("name", cid) for cid, v in json.load(f).items()
                    if not is_secondary_channel(v.get("name", ""))}
    except Exception as e:
        print(f"[후보채널 로드 오류] {e}")
        return {}


RSS_NS
