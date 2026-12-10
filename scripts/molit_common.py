#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
국토교통부 실거래가 수집 공통 모듈

- 공공데이터포털 API 호출 (resultCode 확인, 재시도, totalCount 기준 페이지네이션)
- 연도별 JSON 저장소 (월 단위 병합: 조회에 성공한 달만 교체)
- 텔레그램 발송, 금액 포맷
"""

import os
import json
import time
import hashlib
import datetime
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET

KST = datetime.timezone(datetime.timedelta(hours=9))
SCHEMA_VERSION = 2

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")
CACHE_DIR = os.path.join(ROOT_DIR, "cache")

API_BASE = "https://apis.data.go.kr/1613000"
ENDPOINTS = {
    "apt_trade": f"{API_BASE}/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev",
    "apt_rent": f"{API_BASE}/RTMSDataSvcAptRent/getRTMSDataSvcAptRent",
    "land_trade": f"{API_BASE}/RTMSDataSvcLandTrade/getRTMSDataSvcLandTrade",
    "sh_trade": f"{API_BASE}/RTMSDataSvcSHTrade/getRTMSDataSvcSHTrade",
}

SUCCESS_CODES = {"00", "000"}


# ---------------------------------------------------------------------------
# 시간·포맷 유틸
# ---------------------------------------------------------------------------
def now_kst() -> datetime.datetime:
    return datetime.datetime.now(KST)


def recent_months(count: int, today: datetime.date = None) -> list:
    """오늘 기준 최근 count개월의 'YYYY-MM' 목록 (최신순)"""
    today = today or now_kst().date()
    y, m = today.year, today.month
    out = []
    for _ in range(count):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    return out


def format_korean_money(amount_manwon) -> str:
    """만원 단위 숫자를 '2억 5,000만원' 형태로 변환"""
    if not amount_manwon or amount_manwon <= 0:
        return "0원"
    amount_manwon = int(amount_manwon)
    eok, man = divmod(amount_manwon, 10000)
    if eok and man:
        return f"{eok}억 {man:,}만원"
    if eok:
        return f"{eok}억원"
    return f"{man:,}만원"


def to_int(text) -> int:
    try:
        return int(str(text or "0").replace(",", "").strip() or 0)
    except ValueError:
        return 0


def to_float(text) -> float:
    try:
        return float(str(text or "0").replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def mask_secret(text: str, secret: str) -> str:
    """로그에 API 키가 찍히지 않도록 치환"""
    if not secret:
        return text
    for s in {secret, urllib.parse.quote(secret), urllib.parse.unquote(secret)}:
        if s:
            text = text.replace(s, "***")
    return text


# ---------------------------------------------------------------------------
# 공공데이터포털 API 클라이언트
# ---------------------------------------------------------------------------
class ApiError(Exception):
    """일시적이지 않은 API 오류 (키 오류 등)"""


class QuotaExceeded(ApiError):
    """하루 호출 한도 초과"""


def get_field(item, *tags) -> str:
    """XML item에서 후보 태그 중 처음으로 값이 있는 것을 반환 (대소문자 무시)"""
    wanted = [t.lower() for t in tags]
    children = {child.tag.lower(): child.text for child in item}
    for t in wanted:
        val = children.get(t)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def item_to_dict(item) -> dict:
    return {child.tag: (child.text or "").strip() for child in item}


def parse_response(xml_bytes: bytes):
    """
    응답 XML을 해석해 (items, total_count)를 반환.
    오류 응답이면 ApiError / QuotaExceeded 를 발생시킨다.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        snippet = xml_bytes[:200].decode("utf-8", errors="replace")
        raise ApiError(f"XML 해석 실패: {e} / 응답 앞부분: {snippet}")

    # 게이트웨이 오류 형식 (키 미등록, 한도 초과 등)
    if root.tag == "OpenAPI_ServiceResponse":
        reason = (root.findtext(".//returnReasonCode") or "").strip()
        auth_msg = (root.findtext(".//returnAuthMsg") or "").strip()
        err_msg = (root.findtext(".//errMsg") or "").strip()
        msg = f"{err_msg} / {auth_msg} (코드 {reason})"
        if reason == "22" or "LIMITED" in auth_msg.upper():
            raise QuotaExceeded(msg)
        raise ApiError(msg)

    code = (root.findtext(".//header/resultCode") or root.findtext(".//resultCode") or "").strip()
    msg = (root.findtext(".//header/resultMsg") or root.findtext(".//resultMsg") or "").strip()
    if code and code not in SUCCESS_CODES:
        if code == "22" or "LIMIT" in msg.upper():
            raise QuotaExceeded(f"{msg} (코드 {code})")
        raise ApiError(f"{msg} (코드 {code})")

    items = root.findall(".//item")
    total = to_int(root.findtext(".//totalCount"))
    return items, total


class MolitClient:
    def __init__(self, api_key: str, max_calls: int = None, retries: int = 3, sleep=time.sleep, opener=None):
        raw = (api_key or "").strip()
        self.api_key = urllib.parse.unquote(raw)
        self.max_calls = max_calls
        self.calls = 0
        self.retries = retries
        self.sleep = sleep
        self.opener = opener or self._default_open
        self.seen_tags = {}

    @staticmethod
    def _default_open(url: str) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": "realestate-dashboard/2.0", "Accept": "application/xml"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()

    def _url(self, endpoint: str, params: dict) -> str:
        q = urllib.parse.urlencode(params)
        return f"{endpoint}?serviceKey={urllib.parse.quote(self.api_key, safe='')}&{q}"

    def _call(self, endpoint: str, params: dict):
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise QuotaExceeded(f"이번 실행의 호출 상한({self.max_calls}회)에 도달")
        last_err = None
        for attempt in range(1, self.retries + 1):
            self.calls += 1
            try:
                return parse_response(self.opener(self._url(endpoint, params)))
            except QuotaExceeded:
                raise
            except ApiError as e:
                last_err = e
                # 키 미등록 등은 재시도해도 소용없지만, 포털이 간헐적으로 오류를 돌려주는 경우가 있어 짧게 재시도
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last_err = e
            if attempt < self.retries:
                self.sleep(2 * attempt)
        raise ApiError(mask_secret(str(last_err), self.api_key))

    def fetch_month(self, endpoint: str, lawd_cd: str, ym: str, rows: int = 1000) -> list:
        """한 달치 전체 item 목록 (페이지네이션 포함). 실패 시 예외."""
        deal_ymd = ym.replace("-", "")
        page, out = 1, []
        while True:
            items, total = self._call(endpoint, {
                "LAWD_CD": lawd_cd, "DEAL_YMD": deal_ymd, "pageNo": str(page), "numOfRows": str(rows),
            })
            for it in items:
                for child in it:
                    self.seen_tags.setdefault(endpoint, set()).add(child.tag)
            out.extend(items)
            if not items or len(out) >= total or len(items) < rows:
                break
            page += 1
        return out


# ---------------------------------------------------------------------------
# 거래 식별자
# ---------------------------------------------------------------------------
def assign_ids(records: list, key_fields: list) -> None:
    """
    key_fields로 지문을 만들고, 같은 달에 완전히 같은 거래가 여러 건이면 #2, #3 순번을 붙여 id를 부여.
    입력 순서와 무관하게 같도록 지문 정렬 후 순번을 매긴다.
    """
    groups = {}
    for r in records:
        fp = "|".join(str(r.get(k, "")) for k in key_fields)
        groups.setdefault(fp, []).append(r)
    for fp, rs in groups.items():
        rs.sort(key=lambda r: json.dumps(r, sort_keys=True, ensure_ascii=False))
        for i, r in enumerate(rs, 1):
            raw = f"{fp}#{i}"
            r["id"] = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# 연도별 JSON 저장소
# ---------------------------------------------------------------------------
class YearStore:
    """
    data/<sub>/<YYYY>.json 형식으로 레코드를 보관.
    레코드에는 반드시 'ym'('YYYY-MM') 필드가 있어야 한다.
    """

    def __init__(self, sub: str, data_dir: str = None):
        self.dir = os.path.join(data_dir or DATA_DIR, *sub.split("/"))
        self.sub = sub
        self.records = []
        self._load()

    def _load(self):
        if not os.path.isdir(self.dir):
            return
        for name in sorted(os.listdir(self.dir)):
            if name.endswith(".json") and name[:4].isdigit():
                with open(os.path.join(self.dir, name), encoding="utf-8") as f:
                    self.records.extend(json.load(f).get("records", []))

    def months(self) -> set:
        return {r["ym"] for r in self.records}

    def by_month(self, ym: str) -> list:
        return [r for r in self.records if r["ym"] == ym]

    def replace_month(self, ym: str, records: list) -> None:
        self.records = [r for r in self.records if r["ym"] != ym] + list(records)

    def years(self) -> list:
        return sorted({r["ym"][:4] for r in self.records})

    def save(self) -> list:
        """연도별로 나눠 저장. 내용이 바뀐 파일만 다시 쓴다. 저장된 연도 목록 반환."""
        os.makedirs(self.dir, exist_ok=True)
        by_year = {}
        for r in self.records:
            by_year.setdefault(r["ym"][:4], []).append(r)
        for year, rs in by_year.items():
            rs.sort(key=lambda r: (r.get("date", ""), r.get("id", "")), reverse=True)
            path = os.path.join(self.dir, f"{year}.json")
            payload = json.dumps({"year": int(year), "count": len(rs), "records": rs},
                                 ensure_ascii=False, separators=(",", ":"))
            old = None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    old = f.read()
            if old != payload:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(payload)
        # 레코드가 사라진 연도 파일 정리
        for name in os.listdir(self.dir):
            if name.endswith(".json") and name[:4].isdigit() and name[:4] not in by_year:
                os.remove(os.path.join(self.dir, name))
        return sorted(by_year)


# ---------------------------------------------------------------------------
# 상태 파일 (수집 완료 월, 스키마 버전)
# ---------------------------------------------------------------------------
def state_path(data_dir: str = None) -> str:
    return os.path.join(data_dir or DATA_DIR, "state.json")


def load_state(data_dir: str = None) -> dict:
    path = state_path(data_dir)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state: dict, data_dir: str = None) -> None:
    with open(state_path(data_dir), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)


def save_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------------------
# 텔레그램
# ---------------------------------------------------------------------------
TELEGRAM_LIMIT = 3800


def telegram_send(token: str, chat_id: str, text: str):
    """발송 결과를 (성공 여부, 실패 이유)로 반환. 이유에는 텔레그램이 돌려준 설명을 담고 토큰은 가린다."""
    if not token or not chat_id:
        return False, "토큰 또는 채팅 ID가 비어 있음"
    data = json.dumps({
        "chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status == 200, f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        try:
            desc = json.loads(e.read().decode("utf-8", "replace")).get("description", "")
        except Exception:  # noqa: BLE001
            desc = ""
        return False, mask_secret(f"HTTP {e.code} {desc}".strip(), token)
    except Exception as e:  # noqa: BLE001 - 알림 실패가 수집을 막으면 안 됨
        return False, mask_secret(str(e), token)


def send_telegram(token: str, chat_id: str, text: str) -> bool:
    ok, why = telegram_send(token, chat_id, text)
    if not ok and token and chat_id:
        print(f"  ⚠️ 텔레그램 전송 실패: {why}")
    return ok


def send_telegram_lines(token: str, chat_id: str, header: str, lines: list) -> int:
    """여러 줄을 한도 안에서 묶어 최소한의 메시지로 발송. 보낸 메시지 수 반환."""
    if not lines:
        return 0
    sent, buf = 0, header
    for line in lines:
        if len(buf) + len(line) + 2 > TELEGRAM_LIMIT:
            sent += send_telegram(token, chat_id, buf)
            buf = header + " (이어서)"
            time.sleep(0.5)
        buf += "\n\n" + line
    sent += send_telegram(token, chat_id, buf)
    return sent
