/* 내 자산: 이 브라우저(localStorage)에만 저장. 서버·저장소로 보내지 않는다. */
(function () {
  'use strict';
  const RE = window.RE;
  const KEY = 're.myAssets.v1';
  const GURO_DONGS = ['구로동', '신도림동', '가리봉동', '고척동', '개봉동', '오류동', '궁동', '온수동', '천왕동', '항동'];
  RE.GURO_DONGS = GURO_DONGS;

  const listeners = [];
  const assets = (RE.assets = {
    list() {
      try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch { return []; }
    },
    save(list) {
      localStorage.setItem(KEY, JSON.stringify(list));
      listeners.forEach((fn) => fn(list));
      renderList();
    },
    of(kind) { return assets.list().filter((a) => a.kind === kind); },
    onChange(fn) { listeners.push(fn); },
    open,
  });

  /** 아파트 평형 키 목록 (예: [{key:'84', area:84.97, n:216}]) */
  RE.aptKeys = (records) => {
    const m = {};
    records.forEach((r) => {
      if (!r.key || r.key === '0') return;
      (m[r.key] ||= { key: r.key, areas: [], n: 0 }).n++;
      m[r.key].areas.push(r.area);
    });
    return Object.values(m).map((k) => ({ key: k.key, area: RE.median(k.areas), n: k.n })).sort((a, b) => a.area - b.area);
  };
  RE.keyLabel = (k) => `${k.key}㎡ (${Math.round(RE.pyung(k.area))}평)`;

  // ---------------- 창 ----------------
  const $ = (id) => document.getElementById(id);
  let kind = 'apt';
  let editingId = null;

  function setKind(k) {
    kind = k;
    RE.setPressed($('assetKindSeg'), 'data-kind', k);
    document.querySelectorAll('[data-kind-only]').forEach((el) => { el.hidden = el.dataset.kindOnly !== k; });
  }

  async function fillTargets() {
    const m = await RE.manifest();
    const apt = Object.entries(m.targets).filter(([, t]) => t.kind === 'apt');
    $('afTarget').innerHTML = apt.map(([id, t]) => `<option value="${id}">${RE.esc(t.name)}</option>`).join('');
    $('afDong').innerHTML = GURO_DONGS.map((d) => `<option>${d}</option>`).join('');
    await fillKeys();
  }

  async function fillKeys(selected) {
    const target = $('afTarget').value;
    if (!target) return;
    $('afKey').innerHTML = '<option>불러오는 중…</option>';
    let recs = [];
    await RE.loadRecords(target, (r) => { recs = r; });
    const keys = RE.aptKeys(recs);
    $('afKey').innerHTML = keys.map((k) => `<option value="${k.key}">${RE.keyLabel(k)} · 거래 ${k.n}건</option>`).join('');
    if (selected) $('afKey').value = selected;
  }

  async function open() {
    $('assetModal').hidden = false;
    resetForm();
    renderList();
    try { await fillTargets(); } catch (e) { RE.showError(e); }
  }
  function close() { $('assetModal').hidden = true; }

  function resetForm() {
    editingId = null;
    $('assetForm').reset();
    $('afAreaP').textContent = '';
    $('assetFormTitle').textContent = '자산 추가';
    $('afSubmit').textContent = '추가';
    $('afCancel').hidden = true;
    setKind(kind);
  }

  function describe(a, targets) {
    const buy = a.buyPrice ? ` · 매입 ${RE.money(a.buyPrice)}${a.buyDate ? ` (${a.buyDate})` : ''}` : '';
    if (a.kind === 'apt') {
      const t = targets[a.target];
      return `${RE.esc(t ? t.name : a.target)} · 전용 ${RE.esc(a.key)}㎡${a.floor ? ` · ${a.floor}층` : ''}${buy}`;
    }
    const p = RE.pyung(a.area);
    return `구로구 ${RE.esc(a.dong)} · ${RE.esc(a.type)} · 대지 ${RE.num(a.area, 1)}㎡(${RE.num(p, 1)}평)${a.bldgArea ? ` · 연면적 ${RE.num(a.bldgArea, 1)}㎡` : ''}${buy}`;
  }

  async function renderList() {
    const list = assets.list();
    $('assetCount').textContent = list.length;
    const box = $('assetList');
    if (!box) return;
    if (!list.length) {
      box.innerHTML = '<p class="text-xs text-slate-400 text-center py-2">등록된 자산이 없습니다.</p>';
      return;
    }
    let targets = {};
    try { targets = (await RE.manifest()).targets; } catch { /* 이름만 못 보여줌 */ }
    box.innerHTML = list.map((a) => `
      <div class="flex items-center gap-3 border border-slate-200 rounded-lg px-3 py-2">
        <i class="fa-solid ${a.kind === 'apt' ? 'fa-building text-brand-600' : 'fa-house text-orange-500'}"></i>
        <div class="flex-1 min-w-0">
          <div class="text-sm font-bold truncate">${RE.esc(a.label || (a.kind === 'apt' ? '아파트' : '구로 ' + a.type))}</div>
          <div class="text-[11px] text-slate-500 truncate">${describe(a, targets)}</div>
        </div>
        <button data-edit="${a.id}" class="text-xs text-slate-500 hover:text-brand-700">수정</button>
        <button data-del="${a.id}" class="text-xs text-slate-500 hover:text-rose-600">삭제</button>
      </div>`).join('');
  }

  async function startEdit(id) {
    const a = assets.list().find((x) => x.id === id);
    if (!a) return;
    resetForm();
    editingId = id;
    setKind(a.kind);
    $('assetFormTitle').textContent = '자산 수정';
    $('afSubmit').textContent = '저장';
    $('afCancel').hidden = false;
    $('afLabel').value = a.label || '';
    $('afBuy').value = a.buyPrice || '';
    $('afBuyDate').value = a.buyDate || '';
    if (a.kind === 'apt') {
      $('afTarget').value = a.target;
      $('afFloor').value = a.floor || '';
      await fillKeys(a.key);
    } else {
      $('afType').value = a.type;
      $('afDong').value = a.dong;
      $('afArea').value = a.area || '';
      $('afBldg').value = a.bldgArea || '';
      $('afYear').value = a.buildYear || '';
      $('afArea').dispatchEvent(new Event('input'));
    }
  }

  function submit(e) {
    e.preventDefault();
    const n = (id) => (($(id).value || '').trim() === '' ? null : Number($(id).value));
    const a = {
      id: editingId || `a${Date.now().toString(36)}`,
      kind,
      label: $('afLabel').value.trim(),
      buyPrice: n('afBuy'),
      buyDate: $('afBuyDate').value || null,
    };
    if (kind === 'apt') {
      Object.assign(a, { target: $('afTarget').value, key: $('afKey').value, floor: n('afFloor') });
      if (!a.target || !a.key || !/^\d+$/.test(a.key)) return RE.toast('단지와 전용면적을 선택하세요.');
    } else {
      Object.assign(a, { type: $('afType').value, dong: $('afDong').value, area: n('afArea'), bldgArea: n('afBldg'), buildYear: n('afYear') });
      if (!a.area || a.area <= 0) return RE.toast('대지면적(㎡)을 입력하세요.');
    }
    const list = assets.list();
    const i = list.findIndex((x) => x.id === a.id);
    if (i >= 0) list[i] = a; else list.push(a);
    assets.save(list);
    RE.toast(editingId ? '수정했습니다.' : '추가했습니다.');
    resetForm();
  }

  // 백업 코드: JSON → UTF-8 → base64
  const toCode = (list) => btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(list))));
  const fromCode = (code) => JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(code.trim()), (c) => c.charCodeAt(0))));

  document.addEventListener('DOMContentLoaded', () => {
    renderList();
    $('btnAssets').addEventListener('click', open);
    $('assetModal').addEventListener('click', (e) => {
      if (e.target.id === 'assetModal' || e.target.closest('[data-close]')) close();
      const del = e.target.closest('[data-del]');
      if (del && confirm('이 자산을 삭제할까요?')) {
        assets.save(assets.list().filter((a) => a.id !== del.dataset.del));
        if (editingId === del.dataset.del) resetForm();
      }
      const ed = e.target.closest('[data-edit]');
      if (ed) startEdit(ed.dataset.edit);
    });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
    $('assetKindSeg').addEventListener('click', (e) => { const b = e.target.closest('[data-kind]'); if (b) setKind(b.dataset.kind); });
    $('afTarget').addEventListener('change', () => fillKeys());
    $('afArea').addEventListener('input', () => {
      const v = Number($('afArea').value);
      $('afAreaP').textContent = v > 0 ? `(${RE.num(RE.pyung(v), 1)}평)` : '';
    });
    $('afCancel').addEventListener('click', resetForm);
    $('assetForm').addEventListener('submit', submit);
    $('assetCopy').addEventListener('click', async () => {
      const code = toCode(assets.list());
      $('assetCode').value = code;
      try { await navigator.clipboard.writeText(code); RE.toast('백업 코드를 복사했습니다.'); } catch { $('assetCode').select(); RE.toast('코드를 선택했습니다. 직접 복사하세요.'); }
    });
    $('assetImport').addEventListener('click', () => {
      try {
        const list = fromCode($('assetCode').value);
        if (!Array.isArray(list)) throw new Error();
        const cur = assets.list();
        list.forEach((a) => { if (a && a.id && a.kind && !cur.some((c) => c.id === a.id)) cur.push(a); });
        assets.save(cur);
        RE.toast(`불러왔습니다. (총 ${cur.length}개)`);
        $('assetCode').value = '';
      } catch {
        RE.toast('코드 형식이 올바르지 않습니다.');
      }
    });
  });
})();
