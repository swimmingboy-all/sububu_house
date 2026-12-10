/* 공통 기능: 데이터 로딩, 탭 전환, 통계·포맷 유틸 */
(function () {
  'use strict';

  const RE = (window.RE = {});
  RE.PYUNG = 3.305785;
  RE.COLORS = { s1: '#257de0', s2: '#f47230', grid: '#eef2f6', text: '#64748b' };

  // ---------- 포맷 ----------
  RE.esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /** 만원 → '28억 5,000만' */
  RE.money = (manwon) => {
    if (manwon == null || isNaN(manwon)) return '-';
    manwon = Math.round(manwon);
    if (manwon <= 0) return '0';
    const eok = Math.floor(manwon / 10000), man = manwon % 10000;
    if (eok && man) return `${eok}억 ${man.toLocaleString()}만`;
    if (eok) return `${eok}억`;
    return `${man.toLocaleString()}만`;
  };
  RE.num = (v, d = 0) => (v == null || isNaN(v) ? '-' : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }));
  RE.pct = (v, d = 1) => (v == null || !isFinite(v) ? '-' : `${v >= 0 ? '+' : ''}${v.toFixed(d)}%`);
  RE.pyung = (m2) => (m2 ? m2 / RE.PYUNG : 0);

  // ---------- 통계 ----------
  RE.quantile = (arr, q) => {
    const a = arr.filter((v) => v != null && isFinite(v)).sort((x, y) => x - y);
    if (!a.length) return null;
    const pos = (a.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
    return a[lo] + (a[hi] - a[lo]) * (pos - lo);
  };
  RE.median = (arr) => RE.quantile(arr, 0.5);

  // ---------- 날짜 (한국시간 기준) ----------
  RE.todayKST = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);
  RE.addMonths = (ym, n) => {
    let y = +ym.slice(0, 4), m = +ym.slice(5, 7) + n;
    while (m <= 0) { m += 12; y--; }
    while (m > 12) { m -= 12; y++; }
    return `${y}-${String(m).padStart(2, '0')}`;
  };
  RE.yearsAgo = (years) => {
    const t = RE.todayKST();
    return `${+t.slice(0, 4) - years}${t.slice(4)}`;
  };
  RE.monthRange = (from, to) => {
    const out = [];
    for (let ym = from; ym <= to; ym = RE.addMonths(ym, 1)) out.push(ym);
    return out;
  };

  // ---------- 알림 ----------
  let toastTimer;
  RE.toast = (msg) => {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.classList.remove('opacity-0', 'translate-y-4');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('opacity-0', 'translate-y-4'), 2600);
  };

  RE.setPressed = (container, attr, value) => {
    container.querySelectorAll(`[${attr}]`).forEach((b) => b.setAttribute('aria-pressed', String(b.getAttribute(attr) === String(value))));
  };

  // ---------- 데이터 ----------
  let manifestPromise;
  RE.manifest = () => {
    if (!manifestPromise) {
      manifestPromise = fetch(`data/manifest.json?t=${Date.now()}`, { cache: 'no-store' }).then((r) => {
        if (!r.ok) throw new Error(`manifest.json (HTTP ${r.status})`);
        return r.json();
      });
    }
    return manifestPromise;
  };

  const recordCache = {};
  /**
   * 대상의 연도별 파일을 불러온다. 최근 2개 연도를 먼저 넘겨주고(onUpdate(records, true)),
   * 나머지까지 받으면 다시 넘겨준다(onUpdate(records, false)).
   */
  RE.loadRecords = async (targetId, onUpdate) => {
    if (recordCache[targetId]) { onUpdate(recordCache[targetId], false); return recordCache[targetId]; }
    const m = await RE.manifest();
    const t = m.targets[targetId];
    if (!t) throw new Error(`대상 없음: ${targetId}`);
    const years = [...t.years].sort().reverse();
    const get = (y) => fetch(`data/${t.path}/${y}.json?v=${encodeURIComponent(m.lastRunIso)}`).then((r) => {
      if (!r.ok) throw new Error(`${t.path}/${y}.json (HTTP ${r.status})`);
      return r.json();
    }).then((j) => j.records);
    const first = (await Promise.all(years.slice(0, 2).map(get))).flat();
    if (years.length > 2) {
      onUpdate(first, true);
      const rest = (await Promise.all(years.slice(2).map(get))).flat();
      recordCache[targetId] = first.concat(rest);
    } else {
      recordCache[targetId] = first;
    }
    onUpdate(recordCache[targetId], false);
    return recordCache[targetId];
  };

  RE.downloadCSV = (filename, header, rows) => {
    const cell = (v) => {
      const s = String(v ?? '');
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const csv = '﻿' + [header, ...rows].map((r) => r.map(cell).join(',')).join('\n');
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    const a = Object.assign(document.createElement('a'), { href: url, download: filename });
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    RE.toast(`${rows.length.toLocaleString()}건을 저장했습니다.`);
  };

  // ---------- 차트 공통 옵션 ----------
  RE.chartBase = () => {
    if (window.Chart) {
      Chart.defaults.font.family = 'Pretendard, system-ui, sans-serif';
      Chart.defaults.color = RE.COLORS.text;
    }
    return {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { position: 'top', align: 'end', labels: { usePointStyle: true, pointStyleWidth: 8, boxHeight: 6, font: { size: 11 } } },
        tooltip: { backgroundColor: 'rgba(15,23,42,.92)', padding: 10, titleFont: { size: 12 }, bodyFont: { size: 12 } },
      },
      scales: {
        x: { grid: { display: false }, ticks: { font: { size: 10 }, maxRotation: 0, autoSkipPadding: 12 } },
        y: { grid: { color: RE.COLORS.grid }, border: { display: false }, ticks: { font: { size: 10 } } },
      },
    };
  };

  // ---------- 탭 전환 ----------
  RE.views = {};
  const activated = {};
  function route() {
    const tab = (location.hash || '#apt').slice(1).split('/')[0];
    const id = RE.views[tab] ? tab : 'apt';
    Object.keys(RE.views).forEach((k) => { document.getElementById(`view-${k}`).hidden = k !== id; });
    RE.setPressed(document.querySelector('[role=tablist]'), 'data-tab', id);
    document.title = `${id === 'apt' ? '아파트' : '구로 토지·주택'} · 부동산 실거래 대시보드`;
    if (!activated[id]) {
      activated[id] = true;
      RE.views[id].activate().catch(showError);
    } else if (RE.views[id].refresh) {
      RE.views[id].refresh();
    }
  }

  function showError(err) {
    console.error(err);
    const box = document.getElementById('loadError');
    box.hidden = false;
    box.innerHTML = `<i class="fa-solid fa-triangle-exclamation text-amber-500 text-2xl mb-2 block"></i>
      데이터를 불러오지 못했습니다. (${RE.esc(err.message)})<br>
      <span class="text-xs text-slate-400">로컬에서 볼 때는 파일을 직접 열지 말고 <code>python -m http.server</code> 로 띄워 주세요.</span>`;
  }
  RE.showError = showError;

  function relTime(iso) {
    const diff = (Date.now() - new Date(iso).getTime()) / 1000;
    if (!isFinite(diff)) return '';
    if (diff < 3600) return `${Math.max(1, Math.floor(diff / 60))}분 전`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}시간 전`;
    return `${Math.floor(diff / 86400)}일 전`;
  }

  document.addEventListener('DOMContentLoaded', () => {
    RE.manifest().then((m) => {
      const fails = m.failures && m.failures.length ? ` · <span class="text-rose-600">일부 달 조회 실패: ${RE.esc(m.failures.join(', '))}</span>` : '';
      document.getElementById('syncInfo').innerHTML =
        `매일 1회 자동 수집 · 마지막 수집 ${RE.esc(m.lastRun)} KST (${relTime(m.lastRunIso)})${fails}`;
    }).catch(showError);
    window.addEventListener('hashchange', route);
    route();
  });
})();
