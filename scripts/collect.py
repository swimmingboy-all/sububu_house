#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
실거래 수집 진입점.

  python scripts/collect.py                 # 일일 수집: 최근 6개월을 다시 조회
  python scripts/collect.py --backfill      # 소급 수집: 최근 10년 중 비어 있는 달을 최신순으로 채움
  python scripts/collect.py --backfill --max-calls 800
  python scripts/collect.py --test-telegram # 텔레그램 시험 메시지만 보내고 끝냄 (수집 안 함)

환경변수
  OTTER_API_KEY        공공데이터포털 서비스키 (아파트, 건축물대장)
  GURO_API_KEY         구로 토지·단독다가구용 키 (없으면 OTTER_API_KEY 사용)
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  GURO_TELEGRAM_CHAT_ID  (선택) 구로 알림을 다른 방으로
  ALERT_FILTER         (선택) 관심 조건 JSON. README 참고
  VWORLD_API_KEY, VWORLD_DOMAIN  (선택) VWorld 연결 진단

종료 코드: 0 정상(한도 도달로 멈춘 소급 수집 포함), 1 일부 달 조회 실패, 2 설정 오류
"""

import os
import sys
import json
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from molit_common import (  # noqa: E402
    DATA_DIR, SCHEMA_VERSION, ApiError, MolitClient, QuotaExceeded, YearStore,
    load_state, now_kst, recent_months, save_json, save_state, send_telegram_lines, telegram_send,
)
from targets import APT_TARGETS, GURO_TARGET  # noqa: E402
import fetch_apt  # noqa: E402
import fetch_guro  # noqa: E402
import match_jibun  # noqa: E402

DAILY_MONTHS = 6
BACKFILL_YEARS = 10


def parse_alert_filter(raw: str) -> dict:
    if not raw or not raw.strip():
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError as e:
        print(f"⚠️ ALERT_FILTER 형식 오류로 관심 조건 알림을 끕니다: {e}")
        return {}


def backfill_months(collected: dict, since: str, today=None) -> list:
    """최근 10년 중 일일 수집 구간(최근 6개월)을 제외하고 아직 수집하지 않은 달 (최신순)"""
    window = recent_months(BACKFILL_YEARS * 12, today)[DAILY_MONTHS:]
    return [ym for ym in window if ym not in collected and (not since or ym >= since)]


class Run:
    def __init__(self, args, data_dir=DATA_DIR, client_factory=MolitClient, log=print):
        self.args = args
        self.data_dir = data_dir
        self.log = log
        self.state = load_state(data_dir)
        self.alerts_enabled = (self.state.get("schemaVersion") == SCHEMA_VERSION) and not args.no_alert
        self.state.setdefault("months", {})
        self.filters = parse_alert_filter(os.environ.get("ALERT_FILTER", ""))
        apt_key = os.environ.get("OTTER_API_KEY", "").strip()
        guro_key = os.environ.get("GURO_API_KEY", "").strip() or apt_key
        self.apt_client = client_factory(apt_key, max_calls=args.max_calls) if apt_key else None
        self.guro_client = client_factory(guro_key, max_calls=args.max_calls) if guro_key else None
        self.failures = []
        self.quota_hit = False
        self.events = {}   # target_id -> [event]
        self.seq_log = {}
        self.match_stats = {}

    # ------------------------------------------------------------------
    def months_for(self, target_id: str, since: str = "") -> list:
        collected = self.state["months"].get(target_id, {})
        if self.args.backfill:
            return backfill_months(collected, since)
        months = recent_months(self.args.months)
        return [m for m in months if not since or m >= since]

    def _mark(self, target_id: str, ym: str, count: int):
        self.state["months"].setdefault(target_id, {})[ym] = {
            "at": now_kst().strftime("%Y-%m-%d"), "n": count,
        }

    # ------------------------------------------------------------------
    def run_apt(self):
        if not self.apt_client:
            self.log("⚠️ OTTER_API_KEY 가 없어 아파트 수집을 건너뜁니다.")
            return
        for t in APT_TARGETS:
            store = YearStore(f"apt/{t['id']}", self.data_dir)
            collected = self.state["months"].get(t["id"], {})
            watch_keys = [str(k) for k in self.filters.get(t["id"], [])]
            self.log(f"\n▶ {t['name']}")
            for ym in self.months_for(t["id"], t.get("since", "")):
                if self.quota_hit:
                    break
                try:
                    recs = fetch_apt.fetch_target_month(self.apt_client, t, ym, self.seq_log)
                except QuotaExceeded as e:
                    self.log(f"  ⏸ 호출 한도 도달, 다음 실행에서 이어갑니다: {e}")
                    self.quota_hit = True
                    break
                except ApiError as e:
                    self.log(f"  ❌ {ym} 조회 실패 (기존 보관분 유지): {e}")
                    self.failures.append(f"{t['id']} {ym}")
                    continue
                if self.alerts_enabled and ym in collected:
                    evs = fetch_apt.detect_events(t, store.records, recs, watch_keys)
                    self.events.setdefault(t["id"], []).extend(evs)
                store.replace_month(ym, recs)
                self._mark(t["id"], ym, len(recs))
                self.log(f"  · {ym}: {len(recs)}건")
            store.save()

    def run_guro(self):
        if not self.guro_client:
            self.log("⚠️ GURO_API_KEY / OTTER_API_KEY 가 없어 구로 수집을 건너뜁니다.")
            return
        t = GURO_TARGET
        store = YearStore("guro", self.data_dir)
        collected = self.state["months"].get(t["id"], {})
        flt = self.filters.get("guro") or {}
        self.log(f"\n▶ {t['name']}")
        for ym in self.months_for(t["id"]):
            if self.quota_hit:
                break
            try:
                recs = fetch_guro.fetch_month(self.guro_client, t["lawd_cd"], ym)
            except QuotaExceeded as e:
                self.log(f"  ⏸ 호출 한도 도달, 다음 실행에서 이어갑니다: {e}")
                self.quota_hit = True
                break
            except ApiError as e:
                self.log(f"  ❌ {ym} 조회 실패 (기존 보관분 유지): {e}")
                self.failures.append(f"guro {ym}")
                continue
            # 이전에 계산한 지번 추정 결과는 그대로 이어받는다
            prev_match = {r["id"]: r["match"] for r in store.by_month(ym) if "match" in r}
            for r in recs:
                if r["id"] in prev_match:
                    r["match"] = prev_match[r["id"]]
            if self.alerts_enabled and ym in collected:
                self.events.setdefault("guro", []).extend(fetch_guro.detect_events(store.records, recs, flt))
            store.replace_month(ym, recs)
            self._mark(t["id"], ym, len(recs))
            self.log(f"  · {ym}: {len(recs)}건")

        if not self.args.skip_match and not self.quota_hit:
            # 건축물대장은 아파트와 같은 포털 키로 조회 (활용신청 필요)
            try:
                self.match_stats = match_jibun.apply_matching(
                    store.records, self.apt_client or self.guro_client, self.log)
                if self.match_stats:
                    self.log(f"  · 지번 추정: {self.match_stats}")
            except QuotaExceeded as e:
                self.log(f"  ⏸ 지번 추정 중 호출 한도 도달: {e}")
        store.save()

    # ------------------------------------------------------------------
    def write_manifest(self):
        now = now_kst()
        targets = {}
        for t in APT_TARGETS:
            store = YearStore(f"apt/{t['id']}", self.data_dir)
            months = sorted(store.months())
            targets[t["id"]] = {
                "kind": "apt", "name": t["name"], "region": t["region"], "desc": t["desc"],
                "naver": t["naver"], "path": f"apt/{t['id']}", "years": store.years(),
                "count": len(store.records), "from": months[0] if months else None,
                "to": months[-1] if months else None,
            }
        store = YearStore("guro", self.data_dir)
        months = sorted(store.months())
        targets["guro"] = {
            "kind": "guro", "name": GURO_TARGET["name"], "region": GURO_TARGET["region"],
            "path": "guro", "years": store.years(), "count": len(store.records),
            "from": months[0] if months else None, "to": months[-1] if months else None,
        }
        save_json(os.path.join(self.data_dir, "manifest.json"), {
            "schemaVersion": SCHEMA_VERSION,
            "lastRun": now.strftime("%Y-%m-%d %H:%M"),
            "lastRunIso": now.isoformat(timespec="seconds"),
            "lastMode": "backfill" if self.args.backfill else "daily",
            "failures": self.failures,
            "targets": targets,
        })

    def send_alerts(self):
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        guro_chat = os.environ.get("GURO_TELEGRAM_CHAT_ID", "").strip() or chat
        if not self.alerts_enabled:
            self.log("\nℹ️ 최초 실행(또는 데이터 형식 변경 후 첫 실행)이라 알림을 보내지 않습니다.")
            return
        total = sum(len(v) for v in self.events.values())
        if not total:
            self.log("\nℹ️ 알림 대상(신고가·해제·관심 조건) 거래가 없습니다.")
            return
        if not token or not chat:
            self.log(f"\nℹ️ 알림 대상 {total}건이 있으나 텔레그램 설정이 없어 보내지 않습니다.")
            return
        for t in APT_TARGETS:
            evs = self.events.get(t["id"], [])
            lines = [fetch_apt.describe_event(t, e) for e in evs]
            n = send_telegram_lines(token, chat, f"🏢 <b>{t['name']}</b> 실거래 알림 ({len(evs)}건)", lines)
            if n:
                self.log(f"📱 {t['name']} 알림 {len(evs)}건 발송")
        evs = self.events.get("guro", [])
        lines = [fetch_guro.describe_event(e) for e in evs]
        if send_telegram_lines(token, guro_chat, f"🏠 <b>구로구 토지·단독/다가구</b> 실거래 알림 ({len(evs)}건)", lines):
            self.log(f"📱 구로 알림 {len(evs)}건 발송")

    def print_diagnostics(self):
        if self.seq_log:
            self.log("\n[단지 매칭 확인] 단지명 / 법정동 / 단지일련번호(aptSeq) : 건수")
            for (nm, umd, seq), n in sorted(self.seq_log.items()):
                self.log(f"  {nm} / {umd} / {seq or '-'} : {n}")
        for client in {self.apt_client, self.guro_client} - {None}:
            for ep, tags in client.seen_tags.items():
                self.log(f"\n[응답 태그] {ep.rsplit('/', 1)[-1]}: {', '.join(sorted(tags))}")
            self.log(f"[API 호출 수] {client.calls}")

    # ------------------------------------------------------------------
    def execute(self) -> int:
        mode = "소급 수집" if self.args.backfill else f"일일 수집(최근 {self.args.months}개월)"
        self.log(f"=== 실거래 {mode} 시작 {now_kst().strftime('%Y-%m-%d %H:%M')} KST ===")
        if not self.apt_client and not self.guro_client:
            self.log("❌ API 키가 하나도 없습니다. GitHub Secrets를 확인하세요.")
            return 2
        if not self.args.only or self.args.only == "apt":
            self.run_apt()
        if not self.args.only or self.args.only == "guro":
            self.run_guro()

        self.state["schemaVersion"] = SCHEMA_VERSION
        save_state(self.state, self.data_dir)
        self.write_manifest()
        self.send_alerts()
        self.print_diagnostics()
        match_jibun.diagnose_vworld(os.environ.get("VWORLD_API_KEY", "").strip(),
                                    os.environ.get("VWORLD_DOMAIN", "").strip(), self.log)

        if self.args.backfill:
            left = {t["id"]: len(self.months_for(t["id"], t.get("since", ""))) for t in APT_TARGETS}
            left["guro"] = len(self.months_for("guro"))
            self.log(f"\n[소급 수집 남은 달] {left}")
        if self.failures:
            self.log(f"\n❌ 조회 실패한 달: {', '.join(self.failures)} (다음 실행에서 다시 시도)")
            return 1
        self.log("\n=== 완료 ===")
        return 0


DASHBOARD_URL = "https://swimmingboy-all.github.io/sububu_house/"


def test_telegram(log=print) -> int:
    """시험 메시지 발송. 0 성공, 1 발송 실패, 2 설정 없음."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    guro_chat = os.environ.get("GURO_TELEGRAM_CHAT_ID", "").strip()
    log("=== 텔레그램 시험 발송 ===")
    log(f"  TELEGRAM_BOT_TOKEN: {'있음' if token else '없음'} · TELEGRAM_CHAT_ID: {'있음' if chat else '없음'}"
        f" · GURO_TELEGRAM_CHAT_ID: {'있음' if guro_chat else '없음(기본 방 사용)'}")
    if not token or not chat:
        log("❌ TELEGRAM_BOT_TOKEN과 TELEGRAM_CHAT_ID를 GitHub Secrets에 등록하세요.")
        return 2
    stamp = now_kst().strftime("%Y-%m-%d %H:%M")
    rooms = [("기본 알림 방(아파트·구로)" if not guro_chat or guro_chat == chat else "아파트 알림 방", chat)]
    if guro_chat and guro_chat != chat:
        rooms.append(("구로 알림 방", guro_chat))
    failed = 0
    for label, cid in rooms:
        text = (f"✅ <b>실거래 알림 시험 메시지</b>\n{label}에 정상 연결됐습니다.\n"
                f"보낸 시각: {stamp} KST\n앞으로 신고가·해제·관심 조건 거래가 이 방으로 옵니다.\n{DASHBOARD_URL}")
        ok, why = telegram_send(token, cid, text)
        log(f"  {'✅' if ok else '❌'} {label}: {'발송 성공' if ok else '실패 - ' + why}")
        failed += not ok
    if failed:
        log("\n실패 이유가 'Unauthorized'면 봇 토큰이, 'chat not found'면 채팅 ID가 틀렸거나"
            " 봇에게 먼저 말을 건 적이 없는 경우입니다(텔레그램에서 봇에게 /start 를 보내세요).")
        return 1
    return 0


def build_parser():
    p = argparse.ArgumentParser(description="국토부 실거래 수집")
    p.add_argument("--backfill", action="store_true", help="최근 10년 중 비어 있는 달을 채움")
    p.add_argument("--months", type=int, default=DAILY_MONTHS, help="일일 수집 시 다시 조회할 최근 개월 수")
    p.add_argument("--max-calls", type=int, default=None, help="이번 실행의 API 호출 상한 (키별)")
    p.add_argument("--only", choices=["apt", "guro"], help="한쪽만 수집")
    p.add_argument("--no-alert", action="store_true", help="알림을 보내지 않음")
    p.add_argument("--skip-match", action="store_true", help="지번 추정을 건너뜀")
    p.add_argument("--test-telegram", action="store_true", help="텔레그램 시험 메시지만 보내고 끝냄")
    return p


def main():
    args = build_parser().parse_args()
    if args.test_telegram:
        sys.exit(test_telegram())
    sys.exit(Run(args).execute())


if __name__ == "__main__":
    main()
