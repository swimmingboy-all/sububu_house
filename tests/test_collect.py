# -*- coding: utf-8 -*-
"""
수집기 테스트 (실제 API를 부르지 않고 가짜 응답 사용)
실행: python -m unittest discover -s tests -v   (pytest로도 실행 가능)
"""
import os
import sys
import json
import shutil
import tempfile
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import molit_common as mc  # noqa: E402
import fetch_apt  # noqa: E402
import fetch_guro  # noqa: E402
import match_jibun  # noqa: E402
import collect  # noqa: E402


# ---------------------------------------------------------------------------
# 가짜 응답 만들기
# ---------------------------------------------------------------------------
def xml_ok(items: list, total: int = None, code: str = "000") -> bytes:
    body = "".join("<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in it.items()) + "</item>" for it in items)
    total = len(items) if total is None else total
    return (f"<response><header><resultCode>{code}</resultCode><resultMsg>OK</resultMsg></header>"
            f"<body><items>{body}</items><numOfRows>1000</numOfRows><pageNo>1</pageNo>"
            f"<totalCount>{total}</totalCount></body></response>").encode("utf-8")


XML_QUOTA = (b"<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
             b"<returnAuthMsg>LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR</returnAuthMsg>"
             b"<returnReasonCode>22</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
XML_KEY_ERR = (b"<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
               b"<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
               b"<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")


def apt_trade(day, area, floor, amount, cancel="", name="헬리오시티", umd="가락동", seq="11710-1234"):
    return {"aptNm": name, "umdNm": umd, "aptSeq": seq, "dealYear": "2026", "dealMonth": "11",
            "dealDay": str(day), "excluUseAr": str(area), "floor": str(floor), "dealAmount": f"{amount:,}",
            "aptDong": "", "cdealType": cancel, "cdealDay": "20261201" if cancel else "", "dealingGbn": "중개거래"}


def apt_rent(day, area, floor, deposit, rent=0):
    return {"aptNm": "헬리오시티", "umdNm": "가락동", "aptSeq": "11710-1234", "dealYear": "2026", "dealMonth": "11",
            "dealDay": str(day), "excluUseAr": str(area), "floor": str(floor), "deposit": f"{deposit:,}",
            "monthlyRent": str(rent), "contractType": "신규"}


class FakeApi:
    """엔드포인트·월별로 정해 둔 응답을 돌려주는 가짜 opener"""

    def __init__(self, routes: dict):
        self.routes = routes      # (endpoint_key, ym) -> bytes 또는 list[bytes](페이지별)
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        base, query = url.split("?", 1)
        q = dict(urllib.parse.parse_qsl(query))
        key = next(k for k, v in {**mc.ENDPOINTS, "bld": match_jibun.BLD_TITLE_URL}.items() if v == base)
        ym = q.get("DEAL_YMD", "")
        ym = f"{ym[:4]}-{ym[4:]}" if ym else q.get("bjdongCd")
        resp = self.routes.get((key, ym), xml_ok([]))
        if isinstance(resp, list):
            return resp[int(q["pageNo"]) - 1]
        if isinstance(resp, Exception):
            raise resp
        return resp


def client_with(api: FakeApi, **kw):
    return mc.MolitClient("TEST%2BKEY", opener=api, sleep=lambda s: None, **kw)


# ---------------------------------------------------------------------------
class ParseResponseTest(unittest.TestCase):
    def test_ok(self):
        items, total = mc.parse_response(xml_ok([{"a": "1"}], total=1))
        self.assertEqual((len(items), total), (1, 1))

    def test_result_code_error(self):
        with self.assertRaises(mc.ApiError):
            mc.parse_response(xml_ok([], code="99"))

    def test_quota(self):
        with self.assertRaises(mc.QuotaExceeded):
            mc.parse_response(XML_QUOTA)

    def test_key_error_is_not_quota(self):
        with self.assertRaises(mc.ApiError) as cm:
            mc.parse_response(XML_KEY_ERR)
        self.assertNotIsInstance(cm.exception, mc.QuotaExceeded)

    def test_garbage(self):
        with self.assertRaises(mc.ApiError):
            mc.parse_response(b"<html>gateway timeout")


class ClientTest(unittest.TestCase):
    def test_pagination_over_1000(self):
        page1 = [apt_trade(1, 84.97, 5, 280000)] * 1000
        page2 = [apt_trade(2, 84.97, 6, 281000)] * 250
        api = FakeApi({("apt_trade", "2026-11"): [xml_ok(page1, 1250), xml_ok(page2, 1250)]})
        items = client_with(api).fetch_month(mc.ENDPOINTS["apt_trade"], "11710", "2026-11")
        self.assertEqual(len(items), 1250)
        self.assertEqual(len(api.urls), 2)

    def test_https_and_key_encoding(self):
        api = FakeApi({})
        client_with(api).fetch_month(mc.ENDPOINTS["apt_trade"], "11710", "2026-11")
        self.assertTrue(api.urls[0].startswith("https://"))
        self.assertIn("serviceKey=TEST%2BKEY", api.urls[0])   # 이중 인코딩되지 않음

    def test_retry_then_fail(self):
        api = FakeApi({("apt_trade", "2026-11"): xml_ok([], code="99")})
        with self.assertRaises(mc.ApiError):
            client_with(api).fetch_month(mc.ENDPOINTS["apt_trade"], "11710", "2026-11")
        self.assertEqual(len(api.urls), 3)

    def test_max_calls(self):
        api = FakeApi({})
        c = client_with(api, max_calls=1)
        c.fetch_month(mc.ENDPOINTS["apt_trade"], "11710", "2026-11")
        with self.assertRaises(mc.QuotaExceeded):
            c.fetch_month(mc.ENDPOINTS["apt_trade"], "11710", "2026-10")


class AptParseTest(unittest.TestCase):
    def setUp(self):
        self.target = {"id": "helio", "name": "헬리오", "keyword": "헬리오시티", "dong_keyword": "가락",
                       "apt_seq": "", "lawd_cd": "11710"}

    def test_trade_rent_and_cancel(self):
        api = FakeApi({
            ("apt_trade", "2026-11"): xml_ok([
                apt_trade(3, 84.97, 10, 290000),
                apt_trade(4, 84.97, 11, 300000, cancel="O"),
                apt_trade(5, 84.97, 12, 295000, name="다른단지"),
            ]),
            ("apt_rent", "2026-11"): xml_ok([apt_rent(6, 59.96, 3, 100000), apt_rent(7, 39.12, 2, 20000, 80)]),
        })
        recs = fetch_apt.fetch_target_month(client_with(api), self.target, "2026-11", {})
        self.assertEqual(len(recs), 4)
        deals = sorted(r["deal"] for r in recs)
        self.assertEqual(deals, ["매매", "매매", "월세", "전세"])
        cancelled = [r for r in recs if r.get("cancelled")]
        self.assertEqual(len(cancelled), 1)
        self.assertEqual(recs[0]["key"] if recs[0]["deal"] == "매매" else "84", "84")
        self.assertTrue(all(r.get("aptDong", "") == "" for r in recs))   # 동 없으면 빈 값 (가짜 '5층 거래동' 없음)

    def test_apt_seq_pin(self):
        t = dict(self.target, apt_seq="11710-9999")
        api = FakeApi({("apt_trade", "2026-11"): xml_ok([apt_trade(3, 84.97, 10, 290000)])})
        self.assertEqual(fetch_apt.fetch_target_month(client_with(api), t, "2026-11", {}), [])

    def test_ids_stable_and_unique_for_duplicates(self):
        a = [{"ym": "2026-11", "date": "2026-11-01", "deal": "매매", "area": 84.97, "floor": 5,
              "price": 1, "deposit": 0, "rent": 0} for _ in range(2)]
        b = [dict(x) for x in a]
        mc.assign_ids(a, fetch_apt.APT_ID_KEYS)
        mc.assign_ids(b, fetch_apt.APT_ID_KEYS)
        self.assertNotEqual(a[0]["id"], a[1]["id"])
        self.assertEqual({x["id"] for x in a}, {x["id"] for x in b})

    def test_cancel_does_not_change_id(self):
        a = fetch_apt.parse_trade(mc.parse_response(xml_ok([apt_trade(3, 84.97, 10, 290000)]))[0][0], "2026-11")
        b = fetch_apt.parse_trade(mc.parse_response(xml_ok([apt_trade(3, 84.97, 10, 290000, "O")]))[0][0], "2026-11")
        mc.assign_ids([a], fetch_apt.APT_ID_KEYS)
        mc.assign_ids([b], fetch_apt.APT_ID_KEYS)
        self.assertEqual(a["id"], b["id"])


def _apt(ym, price, key="84", deal="매매", cancelled=False, i=0):
    r = {"ym": ym, "date": f"{ym}-0{1 + i % 9}", "deal": deal, "area": float(key) + 0.9, "key": key,
         "floor": 5 + i, "price": price, "deposit": 0, "rent": 0}
    if cancelled:
        r["cancelled"] = True
    return r


class AptEventsTest(unittest.TestCase):
    T = {"id": "helio", "name": "헬리오"}

    def _old(self):
        old = [_apt("2026-08", 280000, i=0), _apt("2026-09", 285000, i=1), _apt("2026-10", 290000, i=2)]
        mc.assign_ids(old, fetch_apt.APT_ID_KEYS)
        return old

    def test_new_high(self):
        new = [_apt("2026-11", 300000, i=3)]
        mc.assign_ids(new, fetch_apt.APT_ID_KEYS)
        evs = fetch_apt.detect_events(self.T, self._old(), new, [])
        self.assertEqual([e["kind"] for e in evs], ["high"])

    def test_new_low(self):
        new = [_apt("2026-11", 270000, i=3)]
        mc.assign_ids(new, fetch_apt.APT_ID_KEYS)
        self.assertEqual([e["kind"] for e in fetch_apt.detect_events(self.T, self._old(), new, [])], ["low"])

    def test_ordinary_trade_silent_unless_watched(self):
        new = [_apt("2026-11", 286000, i=3)]
        mc.assign_ids(new, fetch_apt.APT_ID_KEYS)
        self.assertEqual(fetch_apt.detect_events(self.T, self._old(), new, []), [])
        self.assertEqual([e["kind"] for e in fetch_apt.detect_events(self.T, self._old(), new, ["84"])], ["watch"])

    def test_cancel(self):
        old = self._old()
        new = [dict(r) for r in old if r["ym"] == "2026-10"]
        new[0]["cancelled"] = True
        self.assertEqual([e["kind"] for e in fetch_apt.detect_events(self.T, old, new, [])], ["cancel"])

    def test_already_known_is_silent(self):
        old = self._old()
        new = [dict(r) for r in old if r["ym"] == "2026-10"]
        self.assertEqual(fetch_apt.detect_events(self.T, old, new, ["84"]), [])


# ---------------------------------------------------------------------------
def _guro(ym, price, area=100.0, dong="구로동", typ="단독", share=False, i=0):
    return {"ym": ym, "date": f"{ym}-0{1 + i % 9}", "cat": "house" if typ != "토지" else "land", "type": typ,
            "dong": dong, "jibun": "1**", "area": area, "bldgArea": 150.0, "price": price, "share": share}


class GuroTest(unittest.TestCase):
    def test_parse_land_tags(self):
        item = mc.parse_response(xml_ok([{
            "umdNm": "구로동", "jibun": "6**", "dealYear": "2026", "dealMonth": "11", "dealDay": "2",
            "dealArea": "150.5", "dealAmount": "120,000", "jimok": "대", "landUse": "제2종일반주거",
            "shareDealingType": "지분", "cdealType": ""}]))[0][0]
        r = fetch_guro.parse_land(item, "2026-11")
        self.assertEqual((r["jimok"], r["landUse"], r["area"], r["share"]), ("대", "제2종일반주거", 150.5, True))

    def test_parse_land_missing_tags_are_none(self):
        item = mc.parse_response(xml_ok([{"umdNm": "구로동", "jibun": "6**", "dealAmount": "1,000", "dealArea": "10"}]))[0][0]
        r = fetch_guro.parse_land(item, "2026-11")
        self.assertIsNone(r["jimok"])     # 예전처럼 '대'로 꾸며 넣지 않음
        self.assertFalse(r["share"])

    def test_parse_house(self):
        item = mc.parse_response(xml_ok([{
            "umdNm": "개봉동", "jibun": "1**", "houseType": "다가구", "plottageAr": "165.2",
            "totalFloorAr": "300.1", "buildYear": "1995", "dealAmount": "150,000", "cdealType": "O"}]))[0][0]
        r = fetch_guro.parse_house(item, "2026-11")
        self.assertEqual((r["type"], r["area"], r["bldgArea"], r["buildYear"]), ("다가구", 165.2, 300.1, "1995"))
        self.assertTrue(r["cancelled"])

    def test_events(self):
        old = [_guro("2026-08", 40000, i=0), _guro("2026-09", 42000, i=1), _guro("2026-10", 41000, i=2),
               _guro("2026-10", 90000, share=True, i=3)]
        mc.assign_ids(old, fetch_guro.GURO_ID_KEYS)
        new = [_guro("2026-11", 45000, i=4), _guro("2026-11", 41500, dong="개봉동", i=5)]
        mc.assign_ids(new, fetch_guro.GURO_ID_KEYS)
        evs = fetch_guro.detect_events(old, new, {"dong": ["개봉동"]})
        self.assertEqual(sorted(e["kind"] for e in evs), ["high", "watch"])

    def test_filter_pyung_range(self):
        r = _guro("2026-11", 1, area=100.0)   # 30.25평
        self.assertTrue(fetch_guro.matches_filter(r, {"pyung": [25, 45]}))
        self.assertFalse(fetch_guro.matches_filter(r, {"pyung": [35, 45]}))


class JibunMatchTest(unittest.TestCase):
    B = [
        {"bun": 123, "ji": 4, "plat": 165.0, "tot": 300.0, "year": "1995", "road": "구로중앙로 1"},
        {"bun": 123, "ji": 4, "plat": 165.0, "tot": 300.0, "year": "1995", "road": "구로중앙로 1"},  # 같은 필지 다른 동
        {"bun": 145, "ji": 0, "plat": 165.3, "tot": 120.0, "year": "1980", "road": ""},
        {"bun": 1456, "ji": 0, "plat": 165.0, "tot": 300.0, "year": "1995", "road": ""},
    ]

    def rec(self, **kw):
        r = {"cat": "house", "dong": "구로동", "jibun": "1**", "area": 165.2, "bldgArea": 300.4, "buildYear": "1995"}
        r.update(kw)
        return r

    def test_unique(self):
        m = match_jibun.match_record(self.rec(), {"구로동": self.B})
        self.assertEqual(m["status"], "unique")
        self.assertEqual(m["candidates"][0]["jibun"], "123-4")

    def test_multi(self):
        m = match_jibun.match_record(self.rec(bldgArea=None, buildYear=None), {"구로동": self.B})
        self.assertEqual(m["status"], "multi")
        self.assertEqual([c["jibun"] for c in m["candidates"]], ["123-4", "145"])

    def test_none(self):
        self.assertEqual(match_jibun.match_record(self.rec(area=50), {"구로동": self.B})["status"], "none")

    def test_no_cache_retries_later(self):
        self.assertEqual(match_jibun.match_record(self.rec(), {})["status"], "nodata")

    def test_san_and_land_skipped(self):
        self.assertIsNone(match_jibun.parse_masked("산1**"))
        self.assertEqual(match_jibun.match_record({"cat": "land", "share": True}, {})["status"], "share")

    @staticmethod
    def bld_pages(total, per_page=100, start=1):
        """서버가 numOfRows와 무관하게 페이지당 per_page건만 주는 상황"""
        pages, n = [], start
        while n < start + total:
            cnt = min(per_page, start + total - n)
            pages.append(xml_ok([{"bun": n + i, "ji": "0", "platArea": "165.0" if n + i == 123 else "90.0",
                                  "totArea": "300.0",
                                  "useAprDay": "19950101", "mainPurpsCdNm": "단독주택", "newPlatPlc": ""}
                                 for i in range(cnt)], total=total))
            n += cnt
        return pages

    def test_fetch_buildings_reads_all_pages_when_server_caps_rows(self):
        api = FakeApi({("bld", "10200"): self.bld_pages(250)})
        blds = match_jibun.fetch_buildings(client_with(api), "구로동")
        self.assertEqual(len(blds), 250)
        self.assertEqual(len(api.urls), 3)

    def test_old_cache_and_old_matches_are_redone(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        os.makedirs(os.path.join(tmp, "buildings"))
        # v1 캐시: 오늘 받았지만 앞부분만 있음 → 버전이 달라 다시 받아야 함
        with open(os.path.join(tmp, "buildings", "10200.json"), "w", encoding="utf-8") as f:
            json.dump({"dong": "구로동", "fetchedAt": mc.now_kst().date().isoformat(), "buildings": []}, f)
        api = FakeApi({("bld", "10200"): self.bld_pages(150)})
        recs = [self.rec(jibun="12*", area=165.0, bldgArea=300.0,       # 120~129 중 면적이 맞는 건 123번지뿐
                         match={"status": "none", "count": 0})]
        with mock.patch.object(match_jibun, "CACHE_DIR", tmp):
            stats = match_jibun.apply_matching(recs, client_with(api), lambda *_: None)
            self.assertEqual(stats, {"unique": 1})
            self.assertEqual(recs[0]["match"]["candidates"][0]["jibun"], "123")
            self.assertEqual(match_jibun.apply_matching(recs, client_with(api), lambda *_: None), {})  # 이미 최신
        self.assertEqual(len(api.urls), 2)   # 두 번째 실행은 캐시 재사용


# ---------------------------------------------------------------------------
class RunTest(unittest.TestCase):
    """collect.Run 전체 흐름: 월 단위 병합, 실패 월 보존, 최초 실행 알림 생략, 소급 수집"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"OTTER_API_KEY": "K", "GURO_API_KEY": "", "TELEGRAM_BOT_TOKEN": "",
                                                "TELEGRAM_CHAT_ID": "", "ALERT_FILTER": "", "VWORLD_API_KEY": ""})
        self.env.start()
        self.today = mock.patch.object(collect, "recent_months",
                                       side_effect=lambda n, today=None: mc.recent_months(n, mc.datetime.date(2026, 11, 20)))
        self.today.start()
        self.logs = []

    def tearDown(self):
        self.env.stop()
        self.today.stop()
        shutil.rmtree(self.dir)

    def run_collect(self, api, *argv):
        args = collect.build_parser().parse_args(["--only", "apt", *argv])
        factory = lambda key, max_calls=None: client_with(api, max_calls=max_calls)  # noqa: E731
        run = collect.Run(args, data_dir=self.dir, client_factory=factory, log=self.logs.append)
        with mock.patch.object(collect, "APT_TARGETS", [{
                "id": "helio", "name": "헬리오", "region": "", "desc": "", "naver": "", "lawd_cd": "11710",
                "keyword": "헬리오시티", "dong_keyword": "가락", "apt_seq": "", "since": "2018-12"}]):
            code = run.execute()
        return run, code

    def test_failed_month_keeps_old_data_and_first_run_is_silent(self):
        base = {("apt_trade", ym): xml_ok([apt_trade(1, 84.97, 5, 280000 + i * 1000)])
                for i, ym in enumerate(mc.recent_months(6, mc.datetime.date(2026, 11, 20)))}
        run, code = self.run_collect(FakeApi(base))
        self.assertEqual(code, 0)
        self.assertFalse(run.alerts_enabled)                      # 최초 실행: 알림 없음
        store = mc.YearStore("apt/helio", self.dir)
        self.assertEqual(len(store.records), 6)

        # 두 번째 실행: 10월 조회 실패 → 10월 보관분 유지, 11월 신고가 감지, 종료 코드 1
        routes = dict(base)
        routes[("apt_trade", "2026-10")] = xml_ok([], code="99")
        routes[("apt_trade", "2026-11")] = xml_ok([apt_trade(1, 84.97, 5, 285000), apt_trade(9, 84.97, 7, 400000)])
        run, code = self.run_collect(FakeApi(routes))
        self.assertEqual(code, 1)
        self.assertTrue(run.alerts_enabled)
        store = mc.YearStore("apt/helio", self.dir)
        self.assertEqual(len(store.by_month("2026-10")), 1)
        self.assertEqual([e["kind"] for e in run.events["helio"]], ["high"])
        with open(os.path.join(self.dir, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertEqual(manifest["failures"], ["helio 2026-10"])

    def test_backfill_resumes_after_quota(self):
        api = FakeApi({})
        run, code = self.run_collect(api, "--backfill", "--max-calls", "10")
        self.assertEqual(code, 0)                               # 한도 도달은 실패가 아님
        done = set(run.state["months"]["helio"])
        self.assertEqual(len(done), 5)                           # 월당 2회(매매+전월세) × 5개월
        self.assertEqual(max(done), "2026-05")                   # 일일 구간 바로 이전 달부터 최신순
        run2, _ = self.run_collect(FakeApi({}), "--backfill", "--max-calls", "10")
        self.assertEqual(len(run2.state["months"]["helio"]), 10)
        self.assertFalse(run2.events)                            # 소급 수집분은 알림 없음


class _Resp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TelegramTest(unittest.TestCase):
    TOKEN = "123456:SECRETTOKEN"

    def env(self, **kw):
        base = {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "", "GURO_TELEGRAM_CHAT_ID": ""}
        base.update(kw)
        return mock.patch.dict(os.environ, base)

    def test_missing_config(self):
        logs = []
        with self.env():
            self.assertEqual(collect.test_telegram(logs.append), 2)

    def test_sends_to_both_rooms(self):
        sent = []

        def fake(req, timeout=0):
            sent.append(json.loads(req.data)["chat_id"])
            return _Resp()
        with self.env(TELEGRAM_BOT_TOKEN=self.TOKEN, TELEGRAM_CHAT_ID="111", GURO_TELEGRAM_CHAT_ID="222"), \
                mock.patch.object(mc.urllib.request, "urlopen", fake):
            self.assertEqual(collect.test_telegram(lambda *_: None), 0)
        self.assertEqual(sent, ["111", "222"])

    def test_failure_reason_masks_token(self):
        def fake(req, timeout=0):
            body = json.dumps({"ok": False, "description": "Bad Request: chat not found"}).encode()
            raise mc.urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, __import__("io").BytesIO(body))
        logs = []
        with self.env(TELEGRAM_BOT_TOKEN=self.TOKEN, TELEGRAM_CHAT_ID="111"), \
                mock.patch.object(mc.urllib.request, "urlopen", fake):
            self.assertEqual(collect.test_telegram(logs.append), 1)
        out = "\n".join(logs)
        self.assertIn("chat not found", out)
        self.assertNotIn("SECRETTOKEN", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
