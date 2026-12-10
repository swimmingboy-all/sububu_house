# -*- coding: utf-8 -*-
"""아파트 매매·전월세 실거래 수집 (단지별)"""

import html

from molit_common import (
    ENDPOINTS, ApiError, QuotaExceeded, assign_ids, get_field, to_float, to_int,
    format_korean_money,
)

APT_ID_KEYS = ["ym", "date", "deal", "area", "floor", "price", "deposit", "rent"]


def _date(item, ym: str) -> str:
    y = get_field(item, "dealYear") or ym[:4]
    m = to_int(get_field(item, "dealMonth")) or int(ym[5:7])
    d = to_int(get_field(item, "dealDay")) or 1
    return f"{int(y):04d}-{m:02d}-{d:02d}"


def _floor(item) -> int:
    f = get_field(item, "floor")
    try:
        return int(f)
    except ValueError:
        return 0


def match_target(item, target: dict) -> bool:
    seq = get_field(item, "aptSeq")
    if target.get("apt_seq") and seq:
        return seq == target["apt_seq"]
    name = get_field(item, "aptNm")
    umd = get_field(item, "umdNm")
    return target["keyword"] in name and (target["dong_keyword"] in umd or not umd)


def area_key(area: float) -> str:
    """전용면적 → 평형 구분 키 (소수점 버림, 예: 84.97 → '84')"""
    return str(int(area)) if area > 0 else "0"


def parse_trade(item, ym: str) -> dict:
    area = round(to_float(get_field(item, "excluUseAr")), 2)
    cancelled = get_field(item, "cdealType").upper() == "O"
    rec = {
        "ym": ym,
        "date": _date(item, ym),
        "deal": "매매",
        "area": area,
        "key": area_key(area),
        "floor": _floor(item),
        "price": to_int(get_field(item, "dealAmount")),
        "deposit": 0,
        "rent": 0,
        "aptDong": get_field(item, "aptDong"),
        "dealing": get_field(item, "dealingGbn"),
    }
    if cancelled:
        rec["cancelled"] = True
        rec["cancelDate"] = get_field(item, "cdealDay")
    return rec


def parse_rent(item, ym: str) -> dict:
    area = round(to_float(get_field(item, "excluUseAr")), 2)
    deposit = to_int(get_field(item, "deposit"))
    rent = to_int(get_field(item, "monthlyRent"))
    rec = {
        "ym": ym,
        "date": _date(item, ym),
        "deal": "월세" if rent > 0 else "전세",
        "area": area,
        "key": area_key(area),
        "floor": _floor(item),
        "price": deposit,
        "deposit": deposit,
        "rent": rent,
        "contractType": get_field(item, "contractType"),   # 신규 / 갱신
        "useRR": get_field(item, "useRRRight"),            # 갱신요구권 사용 여부
        "preDeposit": to_int(get_field(item, "preDeposit")) or None,
        "preRent": to_int(get_field(item, "preMonthlyRent")) or None,
    }
    return rec


def fetch_target_month(client, target: dict, ym: str, seq_log: dict) -> list:
    """한 단지의 한 달치 매매+전월세. 둘 중 하나라도 실패하면 예외 (그 달은 교체하지 않음)."""
    out = []
    for kind, parser in (("apt_trade", parse_trade), ("apt_rent", parse_rent)):
        for it in client.fetch_month(ENDPOINTS[kind], target["lawd_cd"], ym):
            if not match_target(it, target):
                continue
            seq = (get_field(it, "aptNm"), get_field(it, "umdNm"), get_field(it, "aptSeq"))
            seq_log[seq] = seq_log.get(seq, 0) + 1
            rec = parser(it, ym)
            if rec["area"] > 0 and (rec["price"] > 0 or rec["deposit"] > 0):
                out.append(rec)
    assign_ids(out, APT_ID_KEYS)
    return out


# ---------------------------------------------------------------------------
# 알림 판정
# ---------------------------------------------------------------------------
def _ym_minus(ym: str, months: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    m -= months
    while m <= 0:
        m += 12
        y -= 1
    return f"{y:04d}-{m:02d}"


def detect_events(target: dict, old_records: list, new_month_records: list, filter_keys: list) -> list:
    """
    한 달치 새 레코드를 기존 보관분과 비교해 알림 이벤트 목록을 만든다.
    old_records: 이 달을 교체하기 전의 전체 보관 레코드
    반환: [{"kind": "high"|"low"|"cancel"|"watch", "rec": ...}]
    """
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
        if r["deal"] in ("매매", "전세"):
            prior = [p for p in old_records
                     if p["deal"] == r["deal"] and p["key"] == r["key"] and not p.get("cancelled")]
            if len(prior) >= 3 and r["price"] > max(p["price"] for p in prior):
                kind = "high"
            elif r["deal"] == "매매":
                since = _ym_minus(r["ym"], 12)
                recent = [p for p in prior if p["ym"] >= since]
                if len(recent) >= 3 and r["price"] < min(p["price"] for p in recent):
                    kind = "low"
        if kind is None and r["key"] in filter_keys:
            kind = "watch"
        if kind:
            events.append({"kind": kind, "rec": r})
    return events


EVENT_LABEL = {
    "high": "🔺 신고가",
    "low": "🔻 최근 1년 최저가",
    "cancel": "❌ 거래 해제",
    "watch": "🔔 관심 평형 신규 거래",
}


def describe_event(target: dict, ev: dict) -> str:
    r = ev["rec"]
    if r["deal"] == "월세":
        amount = f"{format_korean_money(r['deposit'])} / 월 {r['rent']:,}만원"
    else:
        amount = format_korean_money(r["price"])
    pyeong = r["area"] / 3.305785
    extra = ""
    if r.get("contractType"):
        extra = f" · {html.escape(r['contractType'])}"
    return (
        f"<b>{EVENT_LABEL[ev['kind']]}</b> · {r['deal']}\n"
        f"{html.escape(target['name'])} 전용 {r['area']}㎡({pyeong:.0f}평) {r['floor']}층\n"
        f"계약 {r['date']} · <b>{amount}</b>{extra}"
    )
