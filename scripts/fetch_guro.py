# -*- coding: utf-8 -*-
"""구로구 토지 + 단독·다가구 매매 실거래 수집"""

import html

from molit_common import (
    ENDPOINTS, assign_ids, get_field, to_float, to_int, format_korean_money,
)

GURO_ID_KEYS = ["ym", "date", "cat", "type", "dong", "jibun", "area", "bldgArea", "price", "share"]
PYUNG = 3.305785

# 응답 태그명 후보. 실제 태그는 수집 로그의 '응답 태그' 목록으로 확인할 수 있다.
LAND_USE_TAGS = ("landUse", "prposArea1Nm", "용도지역")
JIMOK_TAGS = ("jimok", "lndcgrCodeNm", "지목")
LAND_AREA_TAGS = ("dealArea", "거래면적")
HOUSE_LOT_TAGS = ("plottageAr", "plArea", "대지면적")
HOUSE_FLOOR_TAGS = ("totalFloorAr", "totArea", "연면적")


def _date(item, ym: str) -> str:
    y = get_field(item, "dealYear", "년") or ym[:4]
    m = to_int(get_field(item, "dealMonth", "월")) or int(ym[5:7])
    d = to_int(get_field(item, "dealDay", "일")) or 1
    return f"{int(y):04d}-{m:02d}-{d:02d}"


def _common(item, ym: str) -> dict:
    rec = {
        "ym": ym,
        "date": _date(item, ym),
        "dong": get_field(item, "umdNm", "법정동") or "구로구",
        "jibun": get_field(item, "jibun", "지번"),
        "price": to_int(get_field(item, "dealAmount", "거래금액")),
        "dealing": get_field(item, "dealingGbn"),
    }
    if get_field(item, "cdealType").upper() == "O":
        rec["cancelled"] = True
        rec["cancelDate"] = get_field(item, "cdealDay")
    return rec


def is_share(item) -> bool:
    v = get_field(item, "shareDealingType", "지분거래구분")
    return bool(v) and v not in ("-", "N", "0")


def parse_land(item, ym: str) -> dict:
    rec = _common(item, ym)
    rec.update({
        "cat": "land",
        "type": "토지",
        "jimok": get_field(item, *JIMOK_TAGS) or None,
        "landUse": get_field(item, *LAND_USE_TAGS) or None,
        "area": round(to_float(get_field(item, *LAND_AREA_TAGS)), 2),
        "bldgArea": None,
        "buildYear": None,
        "share": is_share(item),
    })
    return rec


def parse_house(item, ym: str) -> dict:
    rec = _common(item, ym)
    house_type = get_field(item, "houseType", "주택유형") or "단독"
    house_type = "다가구" if "다가구" in house_type else "단독"
    rec.update({
        "cat": "house",
        "type": house_type,
        "jimok": None,
        "landUse": get_field(item, *LAND_USE_TAGS) or None,
        "area": round(to_float(get_field(item, *HOUSE_LOT_TAGS)), 2),
        "bldgArea": round(to_float(get_field(item, *HOUSE_FLOOR_TAGS)), 2) or None,
        "buildYear": get_field(item, "buildYear", "건축년도") or None,
        "share": False,
    })
    return rec


def fetch_month(client, lawd_cd: str, ym: str) -> list:
    """한 달치 토지+단독다가구. 하나라도 실패하면 예외 (그 달은 교체하지 않음)."""
    out = []
    for it in client.fetch_month(ENDPOINTS["land_trade"], lawd_cd, ym):
        rec = parse_land(it, ym)
        if rec["price"] > 0:
            out.append(rec)
    for it in client.fetch_month(ENDPOINTS["sh_trade"], lawd_cd, ym):
        rec = parse_house(it, ym)
        if rec["price"] > 0:
            out.append(rec)
    assign_ids(out, GURO_ID_KEYS)
    return out


# ---------------------------------------------------------------------------
# 알림 판정
# ---------------------------------------------------------------------------
def unit_price_pyung(r: dict) -> float:
    return r["price"] / (r["area"] / PYUNG) if r.get("area") else 0.0


def _ym_minus(ym: str, months: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    m -= months
    while m <= 0:
        m += 12
        y -= 1
    return f"{y:04d}-{m:02d}"


def matches_filter(r: dict, flt: dict) -> bool:
    if not flt:
        return False
    if flt.get("dong") and r["dong"] not in flt["dong"]:
        return False
    if flt.get("type") and r["type"] not in flt["type"]:
        return False
    rng = flt.get("pyung")
    if rng:
        p = (r.get("area") or 0) / PYUNG
        if p < rng[0] or (len(rng) > 1 and rng[1] and p > rng[1]):
            return False
    return True


def detect_events(old_records: list, new_month_records: list, flt: dict) -> list:
    old_ids = {r["id"]: r for r in old_records}
    events = []
    for r in new_month_records:
        prev = old_ids.get(r["id"])
        if prev is not None:
            if r.get("cancelled") and not prev.get("cancelled"):
                events.append({"kind": "cancel", "rec": r})
            continue
        if r.get("cancelled"):
            continue
        kind = None
        if not r.get("share") and r.get("area"):
            since = _ym_minus(r["ym"], 36)
            prior = [p for p in old_records
                     if p["dong"] == r["dong"] and p["type"] == r["type"] and not p.get("share")
                     and not p.get("cancelled") and p.get("area") and p["ym"] >= since]
            if len(prior) >= 3 and unit_price_pyung(r) > max(unit_price_pyung(p) for p in prior):
                kind = "high"
        if kind is None and matches_filter(r, flt):
            kind = "watch"
        if kind:
            events.append({"kind": kind, "rec": r})
    return events


EVENT_LABEL = {
    "high": "🔺 최근 3년 최고 평단가",
    "cancel": "❌ 거래 해제",
    "watch": "🔔 관심 조건 신규 거래",
}


def describe_event(ev: dict) -> str:
    r = ev["rec"]
    pyung = (r.get("area") or 0) / PYUNG
    bldg = f" · 연면적 {r['bldgArea']}㎡" if r.get("bldgArea") else ""
    share = " · 지분거래" if r.get("share") else ""
    use = f" · {html.escape(r['landUse'])}" if r.get("landUse") else ""
    return (
        f"<b>{EVENT_LABEL[ev['kind']]}</b> · {r['type']}\n"
        f"구로구 {html.escape(r['dong'])} {html.escape(r['jibun'])}{use}\n"
        f"계약 {r['date']} · <b>{format_korean_money(r['price'])}</b>\n"
        f"면적 {r['area']}㎡({pyung:.1f}평){bldg} · 평당 {unit_price_pyung(r):,.0f}만원{share}"
    )
