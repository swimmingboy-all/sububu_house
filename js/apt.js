/* 아파트 탭 */
(function () {
  'use strict';
  const RE = window.RE;
  const $ = (id) => document.getElementById(id);
  const PAGE = 60;

  const st = { target: null, key: null, deal: '매매', range: 3, shown: PAGE, records: [], partial: false, targets: {}, loadToken: 0 };
  let chart = null;

  const valid = (r) => !r.cancelled;
  const byDateDesc = (a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0);

  /** 신고가 표시: 같은 평형·유형에서 그때까지의 최고가를 넘은 거래 (앞선 거래 3건 이상일 때) */
  function markHighs(records) {
    const groups = {};
    [...records].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0)).forEach((r) => {
      r._high = false;
      if (r.deal === '월세' || r.cancelled) return;
      const g = (groups[`${r.key}|${r.deal}`] ||= { max: 0, n: 0 });
      if (g.n >= 3 && r.price > g.max) r._high = true;
      g.max = Math.max(g.max, r.price);
      g.n++;
    });
  }

  function subset(deal, key = st.key) {
    return st.records.filter((r) => r.key === key && r.deal === deal && valid(r)).sort(byDateDesc);
  }
  const lastYear = (rs) => { const from = RE.yearsAgo(1); return rs.filter((r) => r.date >= from); };

  /** 평형별 지표 (내 자산 카드에서도 사용) */
  function stats(key) {
    const trade = subset('매매', key), jeonse = subset('전세', key);
    const est = trade.length ? RE.median(trade.slice(0, 3).map((r) => r.price)) : null;
    const ath = trade.reduce((m, r) => (!m || r.price > m.price ? r : m), null);
    const t1 = RE.median(lastYear(trade).map((r) => r.price)), j1 = RE.median(lastYear(jeonse).map((r) => r.price));
    return { trade, jeonse, est, ath, t1, j1, jRatio: t1 && j1 ? (j1 / t1) * 100 : null };
  }

  // ---------------- 렌더링 ----------------
  function renderComplexChips() {
    const ids = Object.keys(st.targets).filter((id) => st.targets[id].kind === 'apt');
    $('aptComplexChips').innerHTML = ids.map((id) => `<button class="chip" data-target="${id}">${RE.esc(st.targets[id].name)}</button>`).join('');
    RE.setPressed($('aptComplexChips'), 'data-target', st.target);
    const t = st.targets[st.target];
    $('aptDesc').textContent = `${t.region} · ${t.desc}`;
    $('aptNaver').href = `https://new.land.naver.com/complexes/${encodeURIComponent(t.naver)}`;
  }

  function renderAreaChips() {
    const keys = RE.aptKeys(st.records);
    const mine = new Set(RE.assets.of('apt').filter((a) => a.target === st.target).map((a) => a.key));
    $('aptAreaChips').innerHTML = '<span class="text-xs font-semibold text-slate-400 pr-1 shrink-0">전용면적</span>' + keys.map((k) =>
      `<button class="chip" data-key="${k.key}">${mine.has(k.key) ? '<i class="fa-solid fa-star text-amber-400 mr-1"></i>' : ''}${RE.keyLabel(k)}<span class="opacity-60 font-medium ml-1">${k.n}</span></button>`).join('');
    RE.setPressed($('aptAreaChips'), 'data-key', st.key);
    RE.setPressed($('aptDealSeg'), 'data-deal', st.deal);
  }

  const kpi = (label, value, sub, extra = '') => `
    <div class="card p-4 ${extra}">
      <div class="kpi-label">${label}</div>
      <div class="kpi-value mt-1">${value}</div>
      <div class="kpi-sub mt-1.5">${sub}</div>
    </div>`;
  const rentText = (r) => `보 ${RE.money(r.deposit)} / 월 ${RE.num(r.rent)}만`;

  function renderKpis() {
    const box = $('aptKpis');
    const area = `${st.key}㎡`;
    if (st.deal === '월세') {
      const rs = subset('월세'), y = lastYear(rs);
      const renew = y.filter((r) => r.contractType);
      const renewN = renew.filter((r) => r.contractType === '갱신').length;
      box.innerHTML = rs.length ? [
        kpi(`${area} 최근 월세 거래`, rentText(rs[0]).replace(' / ', '<br class="sm:hidden"> / '), `${rs[0].date} · ${rs[0].floor}층`),
        kpi('최근 1년 월세 중앙값', y.length ? `${RE.num(RE.median(y.map((r) => r.rent)))}만` : '-', y.length ? `보증금 중앙값 ${RE.money(RE.median(y.map((r) => r.deposit)))}` : '최근 1년 거래 없음'),
        kpi('최근 1년 월세 범위', y.length ? `${RE.num(Math.min(...y.map((r) => r.rent)))}~${RE.num(Math.max(...y.map((r) => r.rent)))}만` : '-', `${y.length}건 · 보증금 조건이 달라 단순 비교 주의`),
        kpi('최근 1년 갱신 계약 비율', renew.length ? `${Math.round((renewN / renew.length) * 100)}%` : '-', renew.length ? `갱신 ${renewN}건 / 신규 ${renew.length - renewN}건` : '계약 구분 정보 없음'),
      ].join('') : kpi(`${area} 월세`, '거래 없음', '수집 기간 내 월세 거래가 없습니다.', 'col-span-2 lg:col-span-4');
      return;
    }
    const s = stats(st.key);
    const rs = st.deal === '매매' ? s.trade : s.jeonse;
    if (!rs.length) {
      box.innerHTML = kpi(`${area} ${st.deal}`, '거래 없음', `수집 기간 내 ${st.deal} 거래가 없습니다.`, 'col-span-2 lg:col-span-4');
      return;
    }
    const y = lastYear(rs);
    const last3 = rs.slice(0, 3);
    const cards = [
      kpi(`${area} 최근 ${st.deal} 거래`, RE.money(rs[0].price), `${rs[0].date} · ${rs[0].floor}층`),
      kpi('최근 3건 중앙값', RE.money(RE.median(last3.map((r) => r.price))), last3.map((r) => RE.money(r.price)).join(' · ')),
      kpi(`최근 1년 ${st.deal} 중앙값`, y.length ? RE.money(RE.median(y.map((r) => r.price))) : '-',
        y.length ? `${RE.money(Math.min(...y.map((r) => r.price)))} ~ ${RE.money(Math.max(...y.map((r) => r.price)))} · ${y.length}건` : '최근 1년 거래 없음'),
    ];
    if (st.deal === '매매') {
      const est = RE.median(last3.map((r) => r.price));
      cards.push(kpi('수집 기간 내 최고가', RE.money(s.ath.price),
        `${s.ath.date} · 최근 3건 중앙값은 최고가 대비 ${RE.pct(((est - s.ath.price) / s.ath.price) * 100)}`));
    } else {
      cards.push(kpi('전세가율 (최근 1년 중앙값)', s.jRatio ? `${s.jRatio.toFixed(1)}%` : '-',
        s.jRatio ? `전세 ${RE.money(s.j1)} ÷ 매매 ${RE.money(s.t1)}` : '최근 1년 매매 또는 전세 거래 없음'));
    }
    box.innerHTML = cards.join('');
  }

  function renderAssets() {
    const box = $('aptAssets');
    const mine = RE.assets.of('apt').filter((a) => a.target === st.target);
    if (!mine.length) {
      box.innerHTML = `<div class="card p-4 md:col-span-2 flex items-center justify-between gap-3 text-xs text-slate-500">
        <span><i class="fa-regular fa-star text-amber-400 mr-1"></i>보유·거주 중인 평형을 '내 자산'에 등록하면 추정 시세와 매입가 대비 변동이 여기에 표시됩니다.</span>
        <button class="shrink-0 font-bold text-amber-700" data-open-assets>등록하기</button></div>`;
      return;
    }
    box.innerHTML = mine.map((a) => {
      const s = stats(a.key);
      const k = RE.aptKeys(st.records).find((x) => x.key === a.key);
      const head = `<div class="flex items-center justify-between gap-2">
          <div class="font-bold text-sm"><i class="fa-solid fa-star text-amber-400 mr-1"></i>${RE.esc(a.label || '내 자산')}
            <span class="text-slate-500 font-medium text-xs ml-1">전용 ${k ? RE.keyLabel(k) : RE.esc(a.key) + '㎡'}${a.floor ? ` · ${a.floor}층` : ''}</span></div>
          <button class="text-xs font-semibold text-brand-700 shrink-0" data-show-key="${RE.esc(a.key)}">이 평형 보기</button></div>`;
      if (!s.est) return `<div class="card p-4 border-amber-200">${head}<p class="text-xs text-slate-500 mt-3">수집 기간 내 이 평형의 매매 거래가 없어 추정 시세를 낼 수 없습니다.</p></div>`;
      const gain = a.buyPrice ? s.est - a.buyPrice : null;
      const rows = [
        ['최근 3건 중앙값(추정 시세)', `<b class="text-base">${RE.money(s.est)}</b>`],
        ['마지막 매매', `${RE.money(s.trade[0].price)} <span class="text-slate-400">${s.trade[0].date} · ${s.trade[0].floor}층</span>`],
        ['수집 기간 내 최고가 대비', `${RE.pct(((s.est - s.ath.price) / s.ath.price) * 100)} <span class="text-slate-400">(최고 ${RE.money(s.ath.price)}, ${s.ath.date})</span>`],
        ['전세가율 (최근 1년)', s.jRatio ? `${s.jRatio.toFixed(1)}%` : '-'],
      ];
      if (gain != null) {
        const cls = gain >= 0 ? 'text-rose-600' : 'text-blue-600';
        rows.splice(1, 0, ['매입가 대비', `<b class="${cls}">${gain >= 0 ? '+' : '-'}${RE.money(Math.abs(gain))} (${RE.pct((gain / a.buyPrice) * 100)})</b> <span class="text-slate-400">매입 ${RE.money(a.buyPrice)}</span>`]);
      }
      return `<div class="card p-4 border-amber-200 bg-amber-50/30">${head}
        <dl class="mt-3 grid grid-cols-[auto,1fr] gap-x-4 gap-y-1.5 text-xs">${rows.map(([k2, v]) => `<dt class="text-slate-500">${k2}</dt><dd>${v}</dd>`).join('')}</dl>
        <p class="text-[10px] text-slate-400 mt-2">추정 시세는 같은 전용면적 최근 매매 3건의 중앙값이며 층·향·동에 따른 차이를 반영하지 않습니다.</p></div>`;
    }).join('');
  }

  function renderChart() {
    const todayYm = RE.todayKST().slice(0, 7);
    const want = RE.addMonths(todayYm, -12 * st.range + 1);
    const recs = st.records.filter((r) => r.key === st.key && valid(r));
    const dataFrom = recs.reduce((m, r) => (r.ym < m ? r.ym : m), todayYm);
    const from = want < dataFrom ? dataFrom : want;
    const months = RE.monthRange(from, todayYm);
    const agg = (deal, field) => months.map((ym) => {
      const v = recs.filter((r) => r.ym === ym && r.deal === deal).map((r) => r[field]);
      return { v: RE.median(v), n: v.length };
    });
    RE.setPressed($('aptRangeSeg'), 'data-range', st.range);
    const base = RE.chartBase();
    let datasets, yFmt, tip;
    if (st.deal === '월세') {
      const rent = agg('월세', 'rent'), dep = agg('월세', 'deposit');
      $('aptChartTitle').textContent = `전용 ${st.key}㎡ 월별 월세 중앙값 (만원)`;
      datasets = [{ label: '월세 중앙값', data: rent.map((x) => x.v), borderColor: RE.COLORS.s2, backgroundColor: RE.COLORS.s2, borderWidth: 2, pointRadius: 3, pointHoverRadius: 5, spanGaps: true, tension: 0.25 }];
      base.plugins.legend.display = false;
      yFmt = (v) => `${RE.num(v)}만`;
      tip = (ctx) => [`월세 중앙값 ${RE.num(ctx.parsed.y)}만 (${rent[ctx.dataIndex].n}건)`, `보증금 중앙값 ${RE.money(dep[ctx.dataIndex].v)}`];
    } else {
      const tr = agg('매매', 'price'), je = agg('전세', 'price');
      $('aptChartTitle').textContent = `전용 ${st.key}㎡ 월별 매매·전세 중앙값 (억원)`;
      const line = (label, arr, color) => ({ label, data: arr.map((x) => (x.v ? x.v / 10000 : null)), borderColor: color, backgroundColor: color, borderWidth: 2, pointRadius: 3, pointHoverRadius: 5, spanGaps: true, tension: 0.25, _n: arr.map((x) => x.n) });
      datasets = [line('매매', tr, RE.COLORS.s1), line('전세', je, RE.COLORS.s2)];
      const ath = recs.filter((r) => r.deal === '매매').reduce((m, r) => Math.max(m, r.price), 0);
      if (ath) datasets.push({ label: '수집 기간 내 최고가', data: months.map(() => ath / 10000), borderColor: '#94a3b8', borderDash: [4, 4], borderWidth: 1, pointRadius: 0, pointHoverRadius: 0, _n: null });
      yFmt = (v) => `${v}억`;
      tip = (ctx) => (ctx.dataset._n ? `${ctx.dataset.label} 중앙값 ${ctx.parsed.y.toFixed(2)}억 (${ctx.dataset._n[ctx.dataIndex]}건)` : `${ctx.dataset.label} ${ctx.parsed.y.toFixed(2)}억`);
    }
    base.scales.y.ticks.callback = yFmt;
    base.plugins.tooltip.callbacks = { label: tip };
    base.plugins.tooltip.filter = (item) => item.parsed.y != null;
    const short = want < dataFrom;
    $('aptChartNote').textContent = short
      ? `보유 데이터는 ${dataFrom}부터입니다. 과거 데이터 소급 수집이 끝나면 선택한 기간 전체가 채워집니다.`
      : '해제(취소)된 거래 제외 · 거래가 없는 달은 선을 이어서 표시';
    if (chart) chart.destroy();
    chart = new Chart($('aptChart'), { type: 'line', data: { labels: months.map((m) => m.replace('-', '.')), datasets }, options: base });
  }

  function badgeList(r) {
    const b = [];
    if (r.cancelled) b.push('<span class="badge bg-slate-200 text-slate-600">해제</span>');
    if (r._high) b.push('<span class="badge bg-rose-50 text-rose-700">신고가</span>');
    if (r.contractType) b.push(`<span class="badge ${r.contractType === '갱신' ? 'bg-violet-50 text-violet-700' : 'bg-slate-100 text-slate-600'}">${RE.esc(r.contractType)}${r.useRR === '사용' ? '·갱신요구권' : ''}</span>`);
    if (r.dealing === '직거래') b.push('<span class="badge bg-amber-50 text-amber-700">직거래</span>');
    return b.join(' ');
  }

  function tableRows() {
    return st.records.filter((r) => r.key === st.key && r.deal === st.deal).sort(byDateDesc);
  }

  function renderTable() {
    const rows = tableRows();
    const myFloors = new Set(RE.assets.of('apt').filter((a) => a.target === st.target && a.key === st.key && a.floor).map((a) => a.floor));
    $('aptTableCount').textContent = `${rows.length.toLocaleString()}건`;
    $('aptTbody').innerHTML = rows.slice(0, st.shown).map((r) => `
      <tr class="${r.cancelled ? 'cancelled' : ''} ${myFloors.has(r.floor) ? 'mine' : ''}">
        <td class="font-mono text-slate-600">${r.date}</td>
        <td>${RE.num(r.area, 2)}㎡ <span class="text-slate-400">${Math.round(RE.pyung(r.area))}평</span></td>
        <td><span class="badge ${r.deal === '매매' ? 'bg-blue-50 text-blue-700' : r.deal === '전세' ? 'bg-orange-50 text-orange-700' : 'bg-amber-50 text-amber-700'}">${r.deal}</span></td>
        <td class="text-right font-bold text-slate-900">${r.deal === '월세' ? rentText(r) : RE.money(r.price)}</td>
        <td>${r.floor}층</td>
        <td>${r.aptDong ? RE.esc(r.aptDong) : '<span class="text-slate-300">-</span>'}</td>
        <td class="keep">${badgeList(r)}</td>
      </tr>`).join('') || '<tr><td colspan="7" class="text-center text-slate-400 py-10">거래 내역이 없습니다.</td></tr>';
    $('aptMoreWrap').hidden = rows.length <= st.shown;
  }

  function render() {
    if (!st.records.length) return;
    renderComplexChips();
    renderAreaChips();
    renderAssets();
    renderKpis();
    renderChart();
    renderTable();
  }

  // ---------------- 데이터 ----------------
  function pickKey() {
    const keys = RE.aptKeys(st.records);
    if (keys.some((k) => k.key === st.key)) return st.key;
    const mine = RE.assets.of('apt').find((a) => a.target === st.target && keys.some((k) => k.key === a.key));
    if (mine) return mine.key;
    return keys.reduce((m, k) => (!m || k.n > m.n ? k : m), null)?.key || null;
  }

  async function load(target) {
    const token = ++st.loadToken;
    st.target = target;
    st.records = [];
    st.key = null;
    st.shown = PAGE;
    renderComplexChips();
    $('aptKpis').innerHTML = '<div class="card p-6 col-span-2 lg:col-span-4 text-center text-sm text-slate-400"><i class="fa-solid fa-circle-notch fa-spin mr-1"></i>불러오는 중…</div>';
    $('aptTbody').innerHTML = '';
    try {
      await RE.loadRecords(target, (recs) => {
        if (token !== st.loadToken) return;   // 그사이 다른 단지를 고른 경우 무시
        st.records = recs;
        markHighs(recs);
        st.key = pickKey();
        render();
      });
    } catch (e) {
      if (token !== st.loadToken) return;
      $('aptKpis').innerHTML = `<div class="card p-6 col-span-2 lg:col-span-4 text-center text-sm text-rose-600">이 단지의 데이터를 불러오지 못했습니다. (${RE.esc(e.message)})</div>`;
      $('aptAssets').innerHTML = '';
      $('aptAreaChips').innerHTML = '';
      if (chart) { chart.destroy(); chart = null; }
    }
  }

  function exportCsv() {
    const t = st.targets[st.target];
    const rows = tableRows().map((r) => [r.date, r.deal, r.area, Math.round(RE.pyung(r.area)), r.deal === '매매' ? r.price : '', r.deposit || '', r.rent || '', r.floor, r.aptDong || '',
      r.cancelled ? '해제' : '', r._high ? '신고가' : '', r.contractType || '', r.dealing || '']);
    RE.downloadCSV(`${t.name}_전용${st.key}_${st.deal}_${RE.todayKST()}.csv`,
      ['계약일', '유형', '전용면적_㎡', '전용_평', '매매가_만원', '보증금_만원', '월세_만원', '층', '동', '해제', '신고가', '계약구분', '거래방식'], rows);
  }

  // ---------------- 이벤트 ----------------
  RE.views.apt = {
    async activate() {
      const m = await RE.manifest();
      st.targets = m.targets;
      const ids = Object.keys(m.targets).filter((id) => m.targets[id].kind === 'apt');
      const mine = RE.assets.of('apt').find((a) => ids.includes(a.target));
      await load(mine ? mine.target : ids[0]);
    },
    refresh() { render(); },
  };

  document.addEventListener('DOMContentLoaded', () => {
    $('aptComplexChips').addEventListener('click', (e) => {
      const b = e.target.closest('[data-target]');
      if (b && b.dataset.target !== st.target) load(b.dataset.target);
    });
    $('aptAreaChips').addEventListener('click', (e) => {
      const b = e.target.closest('[data-key]');
      if (b) { st.key = b.dataset.key; st.shown = PAGE; render(); }
    });
    $('aptDealSeg').addEventListener('click', (e) => {
      const b = e.target.closest('[data-deal]');
      if (b) { st.deal = b.dataset.deal; st.shown = PAGE; render(); }
    });
    $('aptRangeSeg').addEventListener('click', (e) => {
      const b = e.target.closest('[data-range]');
      if (b) { st.range = +b.dataset.range; renderChart(); }
    });
    $('aptAssets').addEventListener('click', (e) => {
      const b = e.target.closest('[data-show-key]');
      if (b) { st.key = b.dataset.showKey; st.deal = '매매'; st.shown = PAGE; render(); }
      if (e.target.closest('[data-open-assets]')) RE.assets.open();
    });
    $('aptMore').addEventListener('click', () => { st.shown += PAGE * 2; renderTable(); });
    $('aptCsv').addEventListener('click', exportCsv);
    RE.assets.onChange(() => { if (st.records.length) render(); });
  });
})();
