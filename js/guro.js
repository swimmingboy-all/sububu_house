/* 구로 토지·단독/다가구 탭 */
(function () {
  'use strict';
  const RE = window.RE;
  const $ = (id) => document.getElementById(id);
  const PAGE = 80;
  const TYPE_LABEL = { 토지: '토지', 단독: '단독주택', 다가구: '다가구주택' };
  const isHouse = (r) => r.cat === 'house';

  const st = { records: [], type: 'all', years: 3, sort: 'date', shown: PAGE, partial: false };
  const charts = {};

  // ---------------- 필터 ----------------
  function readFilters() {
    return {
      type: st.type,
      dong: $('guroDong').value,
      from: $('guroFrom').value,
      to: $('guroTo').value,
      minP: parseFloat($('guroMinP').value) || 0,
      maxP: parseFloat($('guroMaxP').value) || Infinity,
      use: $('guroUse').value,
      kw: $('guroKeyword').value.trim(),
      exShare: $('guroExShare').checked,
      showCancel: $('guroShowCancel').checked,
    };
  }

  function matches(r, f) {
    if (f.type !== 'all' && r.type !== f.type) return false;
    if (f.dong && r.dong !== f.dong) return false;
    if (f.from && r.date < f.from) return false;
    if (f.to && r.date > f.to) return false;
    if (r._p < f.minP || r._p > f.maxP) return false;
    if (f.use && r.landUse !== f.use) return false;
    if (f.kw && !`${r.dong} ${r.jibun} ${(r.match?.candidates || []).map((c) => c.jibun).join(' ')}`.includes(f.kw)) return false;
    return true;
  }

  function setPeriod(years) {
    st.years = years;
    $('guroFrom').value = years ? RE.yearsAgo(years) : '';
    $('guroTo').value = years ? RE.todayKST() : '';
    RE.setPressed($('guroPeriod'), 'data-years', years);
  }

  function resetFilters() {
    st.type = 'all';
    $('guroDong').value = '';
    $('guroMinP').value = '';
    $('guroMaxP').value = '';
    $('guroUse').value = '';
    $('guroKeyword').value = '';
    $('guroExShare').checked = true;
    $('guroShowCancel').checked = false;
    setPeriod(3);
  }

  // ---------------- 통계 ----------------
  const units = (rs) => rs.filter((r) => r._u > 0).map((r) => r._u);

  /** 내 자산과 비슷한 거래: 같은 동·유형, 면적 ±tol, 최근 years년, 해제·지분 제외 */
  function similar(a, years, tol, mergeHouse) {
    const from = RE.yearsAgo(years);
    return st.records.filter((r) => !r.cancelled && !r.share && r._u > 0 && r.dong === a.dong && r.date >= from
      && (r.type === a.type || (mergeHouse && a.type !== '토지' && isHouse(r)))
      && Math.abs(r.area - a.area) <= a.area * tol).sort((x, y) => (x.date < y.date ? 1 : -1));
  }

  function estimate(a) {
    let rs = similar(a, 3, 0.3, false), basis = '같은 동·같은 유형 · 면적 ±30% · 최근 3년';
    let weak = false;
    if (rs.length < 5) {
      const wide = similar(a, 5, 0.5, true);
      if (wide.length > rs.length) {
        rs = wide;
        basis = `같은 동${a.type !== '토지' ? '·단독/다가구 합산' : ''} · 면적 ±50% · 최근 5년 (기준 완화)`;
      }
      weak = true;
    }
    const u = units(rs), p = RE.pyung(a.area);
    return {
      rs, basis, weak,
      mid: u.length ? RE.median(u) * p : null,
      lo: u.length ? RE.quantile(u, 0.25) * p : null,
      hi: u.length ? RE.quantile(u, 0.75) * p : null,
      unit: RE.median(u),
    };
  }

  function similarTo(r, assets) {
    return assets.some((a) => !r.share && r.dong === a.dong && (r.type === a.type || (a.type !== '토지' && isHouse(r)))
      && Math.abs(r.area - a.area) <= a.area * 0.3);
  }

  // ---------------- 렌더링 ----------------
  const kpi = (label, value, sub) => `<div class="card p-4"><div class="kpi-label">${label}</div>
    <div class="kpi-value mt-1">${value}</div><div class="kpi-sub mt-1.5">${sub}</div></div>`;

  function renderKpis(statSet, excluded) {
    const land = statSet.filter((r) => !isHouse(r)), house = statSet.filter(isHouse);
    const uCard = (name, rs) => kpi(`${name} 평당 단가 중앙값`, rs.length ? `${RE.num(RE.median(units(rs)))}<span class="text-sm font-semibold text-slate-500 ml-0.5">만원</span>` : '-',
      rs.length ? `${rs.length}건 · 중간 50% ${RE.num(RE.quantile(units(rs), 0.25))}~${RE.num(RE.quantile(units(rs), 0.75))}만` : '해당 거래 없음');
    const cards = [kpi('거래 건수', `${statSet.length.toLocaleString()}<span class="text-sm font-semibold text-slate-500 ml-0.5">건</span>`,
      `해제 ${excluded.cancel}건${$('guroExShare').checked ? ` · 지분 ${excluded.share}건` : ''} 제외`)];
    if (st.type === 'all') {
      cards.push(uCard('토지', land), uCard('단독·다가구', house));
    } else {
      cards.push(uCard(TYPE_LABEL[st.type], statSet));
      const ps = statSet.map((r) => r._p);
      cards.push(kpi('면적 중앙값', ps.length ? `${RE.num(RE.median(ps), 1)}<span class="text-sm font-semibold text-slate-500 ml-0.5">평</span>` : '-',
        ps.length ? `${RE.num(RE.quantile(ps, 0.25), 1)}~${RE.num(RE.quantile(ps, 0.75), 1)}평 (중간 50%)` : ''));
    }
    cards.push(kpi('거래금액 중앙값', statSet.length ? RE.money(RE.median(statSet.map((r) => r.price))) : '-',
      statSet.length ? `최고 ${RE.money(Math.max(...statSet.map((r) => r.price)))}` : ''));
    $('guroKpis').innerHTML = cards.join('');
  }

  function renderAssets() {
    const mine = RE.assets.of('guro');
    const box = $('guroAssets');
    if (!mine.length) {
      box.innerHTML = `<div class="card p-4 md:col-span-2 flex items-center justify-between gap-3 text-xs text-slate-500">
        <span><i class="fa-regular fa-star text-amber-400 mr-1"></i>보유한 토지·주택을 '내 자산'에 등록하면 비슷한 거래를 모아 추정 시세 범위를 보여 드립니다.</span>
        <button class="shrink-0 font-bold text-amber-700" data-open-assets>등록하기</button></div>`;
      return;
    }
    box.innerHTML = mine.map((a) => {
      const e = estimate(a);
      const head = `<div class="flex items-center justify-between gap-2">
        <div class="font-bold text-sm"><i class="fa-solid fa-star text-amber-400 mr-1"></i>${RE.esc(a.label || '내 자산')}
          <span class="text-slate-500 font-medium text-xs ml-1">${RE.esc(a.dong)} · ${TYPE_LABEL[a.type]} · 대지 ${RE.num(RE.pyung(a.area), 1)}평</span></div>
        <button class="text-xs font-semibold text-brand-700 shrink-0" data-similar="${a.id}">비슷한 거래만 보기</button></div>`;
      if (!e.rs.length) return `<div class="card p-4 border-amber-200">${head}<p class="text-xs text-slate-500 mt-3">조건에 맞는 비슷한 거래가 없어 추정할 수 없습니다. (최근 5년, 면적 ±50%까지 넓혀 찾음)</p></div>`;
      const gain = a.buyPrice && e.mid ? e.mid - a.buyPrice : null;
      const recent = e.rs.slice(0, 3).map((r) => `<li class="flex justify-between gap-2"><span>${r.date} · ${RE.esc(r.jibun)} · ${RE.num(r._p, 1)}평</span><span class="font-semibold">${RE.money(r.price)} <span class="text-slate-400 font-normal">(평당 ${RE.num(r._u)}만)</span></span></li>`).join('');
      return `<div class="card p-4 border-amber-200 bg-amber-50/30">${head}
        <div class="mt-3 flex flex-wrap items-baseline gap-x-3">
          <span class="text-xs text-slate-500">추정 시세 범위</span>
          <span class="text-lg font-extrabold">${RE.money(e.lo)} ~ ${RE.money(e.hi)}</span>
          <span class="text-xs text-slate-500">중앙 ${RE.money(e.mid)} · 평당 ${RE.num(e.unit)}만</span>
        </div>
        ${gain != null ? `<div class="text-xs mt-1">매입가 ${RE.money(a.buyPrice)} 대비 <b class="${gain >= 0 ? 'text-rose-600' : 'text-blue-600'}">${gain >= 0 ? '+' : '-'}${RE.money(Math.abs(gain))} (${RE.pct((gain / a.buyPrice) * 100)})</b></div>` : ''}
        <div class="text-[11px] mt-1 ${e.weak ? 'text-amber-700' : 'text-slate-500'}">${e.weak ? '<i class="fa-solid fa-triangle-exclamation mr-1"></i>표본 부족 · ' : ''}근거 ${e.rs.length}건: ${e.basis}</div>
        <ul class="mt-2 space-y-0.5 text-[11px] text-slate-600">${recent}</ul>
        <p class="text-[10px] text-slate-400 mt-2">비슷한 거래의 평당 단가(중간 50% 범위)에 내 대지면적을 곱한 값입니다. 도로 조건·건물 상태·용도지역은 반영되지 않아 감정가가 아닙니다.</p></div>`;
    }).join('');
  }

  const quarterOf = (date) => `${date.slice(0, 4)} ${Math.floor((+date.slice(5, 7) - 1) / 3) + 1}분기`;

  function renderCharts(statSet) {
    const qs = [...new Set(statSet.map((r) => quarterOf(r.date)))].sort();
    if (qs.length) {   // 빈 분기도 축에 포함
      const all = [];
      for (let y = +qs[0].slice(0, 4); y <= +qs[qs.length - 1].slice(0, 4); y++) for (let q = 1; q <= 4; q++) all.push(`${y} ${q}분기`);
      qs.splice(0, qs.length, ...all.filter((x) => x >= qs[0] && x <= qs[qs.length - 1]));
    }
    const series = [];
    const showLand = st.type === 'all' || st.type === '토지';
    const showHouse = st.type !== '토지';
    if (showLand) series.push({ name: '토지', color: RE.COLORS.s1, rs: statSet.filter((r) => !isHouse(r)) });
    if (showHouse) series.push({ name: st.type === 'all' ? '단독·다가구' : TYPE_LABEL[st.type], color: RE.COLORS.s2, rs: statSet.filter(isHouse) });
    const byQ = (rs) => qs.map((q) => rs.filter((r) => quarterOf(r.date) === q));

    const price = RE.chartBase();
    price.plugins.legend.display = series.length > 1;
    price.scales.y.ticks.callback = (v) => `${RE.num(v)}만`;
    price.plugins.tooltip.filter = (i) => i.parsed.y != null;
    price.plugins.tooltip.callbacks = { label: (c) => `${c.dataset.label} ${RE.num(c.parsed.y)}만원/평 (${c.dataset._n[c.dataIndex]}건)` };
    draw('price', 'guroPriceChart', 'line', {
      labels: qs,
      datasets: series.map((s) => {
        const g = byQ(s.rs);
        return { label: s.name, data: g.map((rs) => RE.median(units(rs))), _n: g.map((rs) => rs.length), borderColor: s.color, backgroundColor: s.color, borderWidth: 2, pointRadius: 3, pointHoverRadius: 5, spanGaps: true, tension: 0.2 };
      }),
    }, price);

    const count = RE.chartBase();
    count.plugins.legend.display = false;
    count.scales.x.stacked = true;
    count.scales.y.stacked = true;
    count.scales.y.ticks.precision = 0;
    count.scales.x.ticks.display = false;
    count.plugins.tooltip.callbacks = { label: (c) => `${c.dataset.label} ${c.parsed.y}건` };
    draw('count', 'guroCountChart', 'bar', {
      labels: qs,
      datasets: series.map((s) => ({ label: s.name, data: byQ(s.rs).map((rs) => rs.length), backgroundColor: s.color, borderColor: '#fff', borderWidth: 1, borderRadius: 3, maxBarThickness: 28 })),
    }, count);

    const lastQ = qs[qs.length - 1];
    $('guroChartNote').textContent = lastQ === quarterOf(RE.todayKST())
      ? `${lastQ}는 진행 중이고 신고 기한(계약 후 30일)이 남아 있어 건수가 적게 보일 수 있습니다.` : '';

    // 그룹별 (법정동 / 용도지역)
    const by = $('guroGroupBy').value;
    const keys = [...new Set(statSet.map((r) => r[by]).filter(Boolean))];
    const groups = keys.map((k) => ({ k, rs: statSet.filter((r) => r[by] === k) }))
      .sort((a, b) => (RE.median(units(b.rs)) || 0) - (RE.median(units(a.rs)) || 0));
    $('guroGroupTitle').textContent = `${by === 'dong' ? '법정동' : '용도지역'}별 평당 단가 중앙값`;
    const grp = RE.chartBase();
    grp.indexAxis = 'y';
    grp.interaction = { mode: 'nearest', intersect: true, axis: 'y' };
    grp.plugins.legend.display = series.length > 1;
    grp.scales.x = { grid: { color: RE.COLORS.grid }, border: { display: false }, ticks: { font: { size: 10 }, callback: (v) => `${RE.num(v)}만` } };
    grp.scales.y = { grid: { display: false }, ticks: { font: { size: 11 } } };
    grp.plugins.tooltip.callbacks = { label: (c) => `${c.dataset.label} ${RE.num(c.parsed.x)}만원/평 (${c.dataset._n[c.dataIndex]}건)` };
    draw('group', 'guroGroupChart', 'bar', {
      labels: groups.map((g) => `${g.k} (${g.rs.length})`),
      datasets: series.map((s) => {
        const per = groups.map((g) => g.rs.filter((r) => (s.name === '토지' ? !isHouse(r) : isHouse(r))));
        return { label: s.name, data: per.map((rs) => RE.median(units(rs))), _n: per.map((rs) => rs.length), backgroundColor: s.color, borderColor: '#fff', borderWidth: 1, borderRadius: 3, maxBarThickness: 14 };
      }),
    }, grp);
  }

  function draw(name, canvasId, type, data, options) {
    if (charts[name]) charts[name].destroy();
    charts[name] = new Chart($(canvasId), { type, data, options });
  }

  function addressCell(r) {
    const m = r.match || {};
    let est = '';
    if (m.status === 'unique') {
      const c = m.candidates[0];
      est = `<div class="mt-0.5"><span class="badge bg-emerald-50 text-emerald-700" title="건축물대장 면적·연면적·건축년도가 일치하는 유일한 지번">추정 ${RE.esc(c.jibun)}</span>
        ${c.road ? `<span class="text-[10px] text-slate-400 ml-1">${RE.esc(c.road)}</span>` : ''}</div>`;
    } else if (m.status === 'multi') {
      est = `<div class="mt-0.5"><span class="badge bg-sky-50 text-sky-700 cursor-help" title="후보: ${RE.esc(m.candidates.map((c) => c.jibun).join(', '))}">후보 ${m.candidates.length}개</span>
        <span class="text-[10px] text-slate-400 ml-1">${RE.esc(m.candidates.map((c) => c.jibun).join(', '))}</span></div>`;
    }
    return `<div class="font-semibold text-slate-900">${RE.esc(r.dong)} ${RE.esc(r.jibun)}</div>${est}`;
  }

  function mapLink(r) {
    const unique = r.match?.status === 'unique';
    const q = `서울 구로구 ${r.dong}${unique ? ' ' + r.match.candidates[0].jibun : ''}`;
    return `<a class="text-emerald-600 hover:text-emerald-800" target="_blank" rel="noopener noreferrer" title="${unique ? '추정 지번으로 검색' : '지번이 가려져 있어 동 단위로 검색'}"
      href="https://map.naver.com/p/search/${encodeURIComponent(q)}"><i class="fa-solid fa-location-dot"></i>${unique ? '' : '<span class="text-[10px] ml-0.5">동</span>'}</a>`;
  }

  const SORTS = {
    date: (a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0),
    unit_desc: (a, b) => b._u - a._u,
    unit_asc: (a, b) => (a._u || Infinity) - (b._u || Infinity),
    price_desc: (a, b) => b.price - a.price,
    area_desc: (a, b) => b.area - a.area,
  };

  function renderTable(rows) {
    const mine = RE.assets.of('guro');
    $('guroTableCount').textContent = `${rows.length.toLocaleString()}건`;
    $('guroTbody').innerHTML = rows.slice(0, st.shown).map((r) => {
      const notes = [];
      if (r.cancelled) notes.push('<span class="badge bg-slate-200 text-slate-600">해제</span>');
      if (r.share) notes.push('<span class="badge bg-violet-50 text-violet-700" title="지분 거래: 면적·단가가 필지 전체와 다를 수 있음">지분</span>');
      if (r.dealing === '직거래') notes.push('<span class="badge bg-amber-50 text-amber-700">직거래</span>');
      if (mine.length && similarTo(r, mine)) notes.push('<span class="badge bg-amber-100 text-amber-800">내 자산과 유사</span>');
      return `<tr class="${r.cancelled ? 'cancelled' : ''}">
        <td><span class="badge ${isHouse(r) ? 'bg-orange-50 text-orange-700' : 'bg-blue-50 text-blue-700'}">${TYPE_LABEL[r.type] || RE.esc(r.type)}</span></td>
        <td class="font-mono text-slate-600">${r.date}</td>
        <td class="keep">${addressCell(r)}</td>
        <td>${RE.esc(r.jimok || '-')}<div class="text-[11px] text-slate-500">${RE.esc(r.landUse || '')}</div></td>
        <td class="text-right"><b>${RE.num(r._p, 1)}평</b><div class="text-[11px] text-slate-400">${RE.num(r.area, 1)}㎡</div></td>
        <td class="text-right">${r.bldgArea ? `${RE.num(RE.pyung(r.bldgArea), 1)}평` : '-'}<div class="text-[11px] text-slate-400">${r.buildYear ? RE.esc(r.buildYear) + '년' : ''}</div></td>
        <td class="text-right font-bold text-slate-900">${RE.money(r.price)}</td>
        <td class="text-right">${r._u ? `${RE.num(r._u)}만` : '-'}</td>
        <td class="keep">${notes.join(' ')}</td>
        <td class="keep text-center">${mapLink(r)}</td></tr>`;
    }).join('') || '<tr><td colspan="10" class="text-center text-slate-400 py-10">조건에 맞는 거래가 없습니다. 필터를 넓혀 보세요.</td></tr>';
    $('guroMoreWrap').hidden = rows.length <= st.shown;
  }

  let lastTable = [];
  function render() {
    if (!st.records.length) return;
    const f = readFilters();
    RE.setPressed($('guroTypeChips'), 'data-type', st.type);
    const base = st.records.filter((r) => matches(r, f));
    const statSet = base.filter((r) => !r.cancelled && !(f.exShare && r.share));
    const excluded = { cancel: base.filter((r) => r.cancelled).length, share: base.filter((r) => r.share && !r.cancelled).length };
    lastTable = base.filter((r) => (f.showCancel || !r.cancelled) && !(f.exShare && r.share)).sort(SORTS[st.sort]);

    const parts = [f.from || f.to ? `${f.from || '처음'} ~ ${f.to || '현재'}` : '전체 기간', f.dong || '구로구 전체'];
    if (f.minP || f.maxP !== Infinity) parts.push(`${f.minP || 0}~${f.maxP === Infinity ? '' : f.maxP}평`);
    $('guroFilterSummary').textContent = parts.join(' · ') + (st.partial ? ' · 과거 데이터 불러오는 중…' : '');

    renderAssets();
    renderKpis(statSet, excluded);
    renderCharts(statSet);
    renderTable(lastTable);
  }

  function fillSelects() {
    const dongs = [...new Set(st.records.map((r) => r.dong))].sort();
    const cur = $('guroDong').value;
    $('guroDong').innerHTML = '<option value="">전체</option>' + dongs.map((d) => `<option>${RE.esc(d)}</option>`).join('');
    $('guroDong').value = dongs.includes(cur) ? cur : '';
    const uses = [...new Set(st.records.map((r) => r.landUse).filter(Boolean))].sort();
    const curU = $('guroUse').value;
    $('guroUse').innerHTML = uses.length
      ? '<option value="">전체</option>' + uses.map((u) => `<option>${RE.esc(u)}</option>`).join('')
      : '<option value="">수집 데이터에 없음</option>';
    $('guroUse').disabled = !uses.length;
    $('guroUse').value = uses.includes(curU) ? curU : '';
    const opt = $('guroGroupBy').querySelector('option[value=landUse]');
    opt.disabled = !uses.length;
    opt.textContent = uses.length ? '용도지역별' : '용도지역별 (데이터 없음)';
  }

  function exportCsv() {
    const rows = lastTable.map((r) => [r.type, r.date, r.dong, r.jibun,
      r.match?.status === 'unique' ? r.match.candidates[0].jibun : r.match?.status === 'multi' ? r.match.candidates.map((c) => c.jibun).join(' / ') : '',
      r.jimok || '', r.landUse || '', r.area, RE.num(r._p, 1), r.bldgArea || '', r.buildYear || '', r.price, Math.round(r._u || 0),
      r.share ? '지분' : '', r.cancelled ? '해제' : '', r.dealing || '']);
    RE.downloadCSV(`구로구_토지·단독다가구_실거래_${RE.todayKST()}.csv`,
      ['유형', '계약일', '법정동', '공개지번(마스킹)', '추정지번', '지목', '용도지역', '면적_㎡', '면적_평', '연면적_㎡', '건축년도', '거래금액_만원', '평당단가_만원', '지분', '해제', '거래방식'], rows);
  }

  // ---------------- 시작 ----------------
  RE.views.guro = {
    async activate() {
      $('guroKpis').innerHTML = '<div class="card p-6 col-span-2 lg:col-span-4 text-center text-sm text-slate-400"><i class="fa-solid fa-circle-notch fa-spin mr-1"></i>불러오는 중…</div>';
      await RE.loadRecords('guro', (recs, partial) => {
        recs.forEach((r) => {
          r._p = RE.pyung(r.area);
          r._u = r._p > 0 ? r.price / r._p : 0;
        });
        st.records = recs;
        st.partial = partial;
        fillSelects();
        render();
      });
    },
    refresh() { render(); },
  };

  document.addEventListener('DOMContentLoaded', () => {
    setPeriod(3);
    const rerender = () => { st.shown = PAGE; render(); };
    $('guroTypeChips').addEventListener('click', (e) => { const b = e.target.closest('[data-type]'); if (b) { st.type = b.dataset.type; rerender(); } });
    $('guroPeriod').addEventListener('click', (e) => { const b = e.target.closest('[data-years]'); if (b) { setPeriod(+b.dataset.years); rerender(); } });
    ['guroFrom', 'guroTo'].forEach((id) => $(id).addEventListener('change', () => { RE.setPressed($('guroPeriod'), 'data-years', -1); rerender(); }));
    ['guroDong', 'guroUse', 'guroExShare', 'guroShowCancel', 'guroGroupBy'].forEach((id) => $(id).addEventListener('change', rerender));
    let t;
    ['guroMinP', 'guroMaxP', 'guroKeyword'].forEach((id) => $(id).addEventListener('input', () => { clearTimeout(t); t = setTimeout(rerender, 250); }));
    $('guroSort').addEventListener('change', () => { st.sort = $('guroSort').value; rerender(); });
    $('guroReset').addEventListener('click', () => { resetFilters(); rerender(); });
    $('guroMore').addEventListener('click', () => { st.shown += PAGE * 2; renderTable(lastTable); });
    $('guroCsv').addEventListener('click', exportCsv);
    $('guroAssets').addEventListener('click', (e) => {
      if (e.target.closest('[data-open-assets]')) RE.assets.open();
      const b = e.target.closest('[data-similar]');
      if (!b) return;
      const a = RE.assets.list().find((x) => x.id === b.dataset.similar);
      if (!a) return;
      resetFilters();
      st.type = a.type;
      $('guroDong').value = a.dong;
      const p = RE.pyung(a.area);
      $('guroMinP').value = Math.floor(p * 0.7);
      $('guroMaxP').value = Math.ceil(p * 1.3);
      rerender();
      $('guroTbody').closest('.card').scrollIntoView({ behavior: 'smooth' });
    });
    RE.assets.onChange(() => { if (st.records.length) render(); });
  });
})();
