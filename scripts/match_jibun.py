# -*- coding: utf-8 -*-
"""
구로구 단독·다가구 거래의 마스킹 지번 추정.

국토부 실거래가는 지번 일부를 가린다(예: 구로동 1**). 공개된 자릿수와
대지면적·연면적·건축년도를 건축물대장(공공데이터포털 건축HUB 표제부)과 대조해
후보 지번을 찾는다. 결과는 '추정'이며 확정이 아니다.

- 유일 일치: 후보 지번 1개
- 후보 여러 개: 2~5개 (6개 이상이면 '일치 없음'과 같게 취급)
- 지분 거래·토지: 추정하지 않음
"""

import os
import json
import re
import datetime
import urllib.parse
import urllib.request

from molit_common import (
    CACHE_DIR, ApiError, MolitClient, QuotaExceeded, get_field, to_float, to_int, now_kst, mask_secret,
)
from targets import GURO_BJDONG, GURO_TARGET

BLD_TITLE_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
CACHE_MAX_AGE_DAYS = 30
MAX_CANDIDATES = 5
# 건축물대장 API는 numOfRows를 크게 줘도 한 페이지에 100건까지만 돌려준다
BLD_ROWS = 100
BLD_MAX_PAGES = 500
# v1 캐시는 위 제한 때문에 동마다 앞부분만 받은 상태였다. 버전이 다르면 다시 받고 다시 추정한다.
CACHE_VERSION = 2
MATCH_VERSION = 2

# 공동주택(아파트·연립·다세대)은 단독·다가구 거래와 무관하므로 캐시에서 뺀다
EXCLUDE_PURPOSE = ("공동주택", "아파트", "연립", "다세대")


# ---------------------------------------------------------------------------
# 마스킹 지번 해석
# ---------------------------------------------------------------------------
def parse_masked(jibun: str):
    """
    '1**' → (pattern_main='1**', pattern_sub=None)
    '12*-3' → ('12*', '3')
    '산1**' → 산 지번은 건축물대장 대지구분이 달라 추정하지 않음 → None
    """
    j = (jibun or "").strip()
    if not j or j.startswith("산"):
        return None
    parts = j.split("-")
    main = parts[0].strip()
    sub = parts[1].strip() if len(parts) > 1 else None
    if not re.fullmatch(r"[0-9*]+", main) or (sub is not None and not re.fullmatch(r"[0-9*]+", sub)):
        return None
    return main, sub


def pattern_match(pattern: str, number: int) -> bool:
    s = str(number)
    if len(s) != len(pattern):
        return False
    return all(p == "*" or p == c for p, c in zip(pattern, s))


def near(a: float, b: float, rel: float = 0.01, abs_tol: float = 0.5) -> bool:
    return abs(a - b) <= max(abs_tol, max(a, b) * rel)


def find_candidates(rec: dict, buildings: list) -> list:
    parsed = parse_masked(rec.get("jibun"))
    if not parsed:
        return []
    main_p, sub_p = parsed
    area = rec.get("area") or 0
    bldg_area = rec.get("bldgArea") or 0
    build_year = str(rec.get("buildYear") or "")
    found = {}
    for b in buildings:
        if not pattern_match(main_p, b["bun"]):
            continue
        if sub_p is not None and not pattern_match(sub_p, b["ji"]):
            continue
        if area and b.get("plat") and not near(area, b["plat"]):
            continue
        if area and not b.get("plat"):
            continue
        if bldg_area and b.get("tot") and not near(bldg_area, b["tot"]):
            continue
        if build_year and b.get("year") and build_year != b["year"]:
            continue
        jb = f"{b['bun']}-{b['ji']}" if b["ji"] else str(b["bun"])
        found.setdefault(jb, b.get("road") or "")
    return [{"jibun": k, "road": v} for k, v in sorted(found.items())]


def match_record(rec: dict, buildings_by_dong: dict) -> dict:
    if rec.get("cat") != "house":
        return {"status": "share" if rec.get("share") else "skip"}
    blds = buildings_by_dong.get(rec.get("dong"))
    if blds is None:
        return {"status": "nodata"}
    cands = find_candidates(rec, blds)
    if len(cands) == 1:
        return {"status": "unique", "candidates": cands, "v": MATCH_VERSION}
    if 2 <= len(cands) <= MAX_CANDIDATES:
        return {"status": "multi", "candidates": cands, "v": MATCH_VERSION}
    return {"status": "none", "count": len(cands), "v": MATCH_VERSION}


# ---------------------------------------------------------------------------
# 건축물대장 캐시
# ---------------------------------------------------------------------------
def _cache_path(dong: str) -> str:
    return os.path.join(CACHE_DIR, "buildings", f"{GURO_BJDONG[dong]}.json")


def load_cache(dong: str):
    path = _cache_path(dong)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def fetch_buildings(client: MolitClient, dong: str) -> list:
    """법정동 전체 건축물대장 표제부(단독·다가구 등)를 받아 필요한 항목만 남긴다."""
    out, page, seen = [], 1, 0
    while True:
        items, total = client._call(BLD_TITLE_URL, {
            "sigunguCd": GURO_TARGET["lawd_cd"], "bjdongCd": GURO_BJDONG[dong],
            "platGbCd": "0", "numOfRows": str(BLD_ROWS), "pageNo": str(page),
        })
        seen += len(items)
        for it in items:
            purpose = get_field(it, "mainPurpsCdNm")
            if any(x in purpose for x in EXCLUDE_PURPOSE):
                continue
            out.append({
                "bun": to_int(get_field(it, "bun")),
                "ji": to_int(get_field(it, "ji")),
                "plat": round(to_float(get_field(it, "platArea")), 2),
                "tot": round(to_float(get_field(it, "totArea")), 2),
                "year": (get_field(it, "useAprDay") or "")[:4],
                "purpose": purpose,
                "road": get_field(it, "newPlatPlc"),
            })
        # 페이지 크기를 가정하지 않고, 실제로 받은 건수가 totalCount에 이를 때까지 넘긴다
        if not items or seen >= total:
            break
        if page >= BLD_MAX_PAGES:
            raise ApiError(f"건축물대장 {dong}: {BLD_MAX_PAGES}페이지를 넘음 (받은 {seen} / 전체 {total})")
        page += 1
    return out


def refresh_cache(client: MolitClient, dongs: set, log=print) -> dict:
    """필요한 동의 캐시를 (30일 경과 시) 갱신하고 {동: 건물목록}을 반환. 실패한 동은 기존 캐시 사용."""
    result = {}
    today = now_kst().date()
    for dong in sorted(dongs):
        if dong not in GURO_BJDONG:
            continue
        cache = load_cache(dong)
        fresh = False
        if cache and cache.get("v") == CACHE_VERSION:
            fetched = datetime.date.fromisoformat(cache["fetchedAt"][:10])
            fresh = (today - fetched).days < CACHE_MAX_AGE_DAYS
        if not fresh:
            try:
                blds = fetch_buildings(client, dong)
                cache = {"v": CACHE_VERSION, "dong": dong, "fetchedAt": today.isoformat(), "buildings": blds}
                path = _cache_path(dong)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
                log(f"  · 건축물대장 {dong}: {len(blds)}건 갱신")
            except QuotaExceeded:
                raise
            except ApiError as e:
                log(f"  ⚠️ 건축물대장 {dong} 조회 실패 (기존 캐시 사용): {e}")
        if cache and cache.get("v") == CACHE_VERSION:   # 예전 형식 캐시로는 추정하지 않음(다음 실행에서 재시도)
            result[dong] = cache["buildings"]
    return result


def apply_matching(records: list, client: MolitClient, log=print) -> dict:
    """match 필드가 없는 단독·다가구 레코드에 추정 결과를 채운다. 상태별 건수 반환."""
    todo = [r for r in records if r.get("cat") == "house" and (r.get("match") or {}).get("v") != MATCH_VERSION]
    for r in records:
        if r.get("cat") == "land" and "match" not in r:
            r["match"] = {"status": "share" if r.get("share") else "skip"}
    if not todo:
        return {}
    buildings = refresh_cache(client, {r["dong"] for r in todo}, log)
    stats = {}
    for r in todo:
        m = match_record(r, buildings)
        if m["status"] != "nodata":
            r["match"] = m
        stats[m["status"]] = stats.get(m["status"], 0) + 1
    return stats


# ---------------------------------------------------------------------------
# VWorld 진단 (토지 지번 추정 방식 결정을 위해 실패 원인만 기록)
# ---------------------------------------------------------------------------
def diagnose_vworld(key: str, domain: str, log=print) -> None:
    if not key:
        return
    params = {
        "service": "data", "request": "GetFeature", "data": "LP_PA_CBND_BUBUN",
        "key": key, "domain": domain or "", "format": "json", "size": "1",
        "attrFilter": "pnu:=:1153010200100010000",
    }
    url = "https://api.vworld.kr/req/data?" + urllib.parse.urlencode(params)
    log("[VWorld 진단] 연결 시험 중...")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "realestate-dashboard/2.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read(400).decode("utf-8", errors="replace")
            log(f"  HTTP {resp.status} / 응답 앞부분: {mask_secret(body, key)}")
    except Exception as e:  # noqa: BLE001 - 진단 목적이라 모든 오류를 기록
        log(f"  ❌ {type(e).__name__}: {mask_secret(str(e), key)}")
        log("  → 시간 초과·연결 거부면 해외(GitHub) IP 차단 가능성이 큽니다. README의 'VWorld' 항목을 참고하세요.")
