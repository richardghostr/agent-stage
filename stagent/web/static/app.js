// ---------- Progression en direct (collecte parallèle, préparation en lot) ----------
(function () {
  const live = document.querySelector('[data-live]');
  const btn = document.querySelector('[data-collect]');
  const label = document.querySelector('[data-collect-label]');
  const batchBox = document.querySelector('[data-batch]');
  let wasRunning = document.body.dataset.collecting === '1';
  let batchWas = batchBox && batchBox.querySelector('[data-batch-progress]') ? true : false;
  let delay = 900;

  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const render = (c) => {
    if (!live) return;
    live.hidden = false;
    const done = c.done || 0, total = c.total || 0;
    const prep = c.state === 'prep';
    live.querySelector('[data-live-title]').textContent = prep ? 'Préparation des candidatures' : c.state === 'notation' ? 'Notation des offres' : 'Recherche en cours';
    live.querySelector('[data-live-count]').textContent = prep ? `${done}/${total} dossiers · ${c.current || ''}`
      : `${done}/${total} sources · ${c.new || 0} nouvelle${(c.new || 0) > 1 ? 's' : ''}`;
    live.querySelector('[data-live-bar]').style.width = total ? `${Math.round((done / total) * 100)}%` : '8%';
    live.querySelector('[data-live-list]').innerHTML = (c.sources || []).map((s) => {
      const cls = s.state === 'ok' ? 'is-ok' : s.state === 'erreur' ? 'is-err' : s.state === 'en cours' ? 'is-run' : '';
      const extra = s.state === 'ok' && s.new ? ` <b>+${s.new}</b>` : '';
      return `<li class="live__src ${cls}" title="${esc(s.message || s.state)}">${esc(s.label)}${extra}</li>`;
    }).join('');
  };

  const tick = async () => {
    let s;
    try {
      const r = await fetch('/etat', { cache: 'no-store' });
      s = await r.json();
    } catch (e) { setTimeout(tick, 4000); return; }
    const c = s.collecte || {};
    const ex = s.express || {};
    const running = s.running || c.running || ex.running;
    if (running) {
      render(c.running || !ex.running ? c : { state: 'prep', done: ex.done, total: ex.total, current: ex.current, sources: [] });
      document.body.dataset.collecting = '1';
      if (btn) btn.disabled = true;
      if (label) label.textContent = c.running ? 'Recherche en cours' : 'Préparation en cours';
    }
    if (wasRunning && !running) {  // terminé : on recharge pour afficher les nouvelles offres
      location.replace(location.pathname + location.search);
      return;
    }
    wasRunning = running;
    const lot = (s.express && s.express.running) ? s.express : (s.import && s.import.running) ? s.import : (s.lot || {});
    if (batchBox && lot.running) {
      const p = batchBox.querySelector('[data-batch-progress]');
      if (p) p.textContent = `${lot.done}/${lot.total}`;
      const cur = batchBox.querySelector('[data-batch-current]');
      if (cur) cur.textContent = lot.current || '';
      batchWas = true;
    } else if (batchWas && !lot.running) {
      location.replace(location.pathname + location.search);
      return;
    }
    if (running || lot.running) { delay = Math.min(delay * 1.15, 2500); setTimeout(tick, delay); }
  };
  if (wasRunning || batchWas) tick();
  // Lancement sans rechargement complet : la barre de progression apparaît tout de suite.
  const runForm = btn && btn.form;
  if (runForm) runForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    btn.disabled = true;
    if (label) label.textContent = 'Recherche en cours';
    document.body.dataset.collecting = '1';
    try { await fetch(runForm.action, { method: 'POST', body: new FormData(runForm) }); } catch (err) { /* l'état dira la suite */ }
    wasRunning = true; delay = 700;
    if (live) render({ done: 0, total: 0, sources: [] });
    setTimeout(tick, 400);
  });
})();

// ---------- Anneaux de score et entonnoir (valeurs posées en JS : la CSP interdit les styles en ligne) ----------
document.querySelectorAll('[data-ring]').forEach((el) => el.style.setProperty('--v', el.dataset.ring));
requestAnimationFrame(() => {
  document.querySelectorAll('[data-funnel]').forEach((el) => {
    const v = Number(el.dataset.funnel) || 0, max = Number(el.dataset.funnelMax) || 1;
    const bar = el.querySelector('.funnel__bar > span');
    if (bar) bar.style.setProperty('--w', `${v ? Math.max(3, Math.round((v / max) * 100)) : 0}%`);
  });
});

// ---------- Liste des offres : filtre instantané, navigation au clavier ----------
(function () {
  const filters = document.querySelector('[data-filters]');
  if (filters) filters.querySelectorAll('[data-autosubmit]').forEach((el) => el.addEventListener('change', () => filters.submit()));
  const list = document.querySelector('[data-offers]');
  const q = document.querySelector('[data-quickfilter]');
  if (list && q) {
    const items = [...list.querySelectorAll('[data-offer]')];
    const count = document.querySelector('[data-count]');
    const none = document.querySelector('[data-noresult]');
    const apply = () => {
      const words = q.value.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').split(/\s+/).filter(Boolean);
      let n = 0;
      items.forEach((it) => {
        const hay = it.dataset.search.normalize('NFD').replace(/[\u0300-\u036f]/g, '');
        const show = words.every((w) => hay.includes(w));
        it.hidden = !show;
        if (show) n++;
      });
      if (count) count.textContent = n;
      if (none) none.hidden = n > 0;
    };
    q.addEventListener('input', apply);
    q.form.addEventListener('submit', (e) => { if (items.length < 500) { e.preventDefault(); apply(); } });
    if (q.value) apply();
  }
})();

// ---------- Raccourcis clavier ----------
(function () {
  const dlg = document.querySelector('[data-shortcuts]');
  document.querySelectorAll('[data-shortcuts-open]').forEach((b) => b.addEventListener('click', () => dlg && dlg.showModal()));
  let sel = -1, gPending = false;
  const visible = () => [...document.querySelectorAll('[data-offer]')].filter((x) => !x.hidden);
  const select = (i) => {
    const it = visible();
    if (!it.length) return;
    sel = Math.max(0, Math.min(it.length - 1, i));
    it.forEach((x, k) => x.classList.toggle('is-sel', k === sel));
    it[sel].scrollIntoView({ block: 'nearest' });
  };
  document.addEventListener('keydown', (e) => {
    const t = e.target;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (t.matches('input, textarea, select, [contenteditable]')) {
      if (e.key === 'Escape') t.blur();
      return;
    }
    const k = e.key.toLowerCase();
    if (gPending) {
      gPending = false;
      const go = { a: '/', o: '/offres', c: '/candidatures', p: '/profil', s: '/sources', r: '/reglages', j: '/journal' }[k];
      if (go) { location.href = go; e.preventDefault(); }
      return;
    }
    if (k === 'g') { gPending = true; setTimeout(() => { gPending = false; }, 1200); return; }
    if (e.key === '/') { const q = document.querySelector('[data-quickfilter]'); if (q) { e.preventDefault(); q.focus(); q.select(); } else { location.href = '/offres'; } return; }
    if (e.key === '?') { if (dlg) dlg.showModal(); return; }
    if (k === 'r') { const b = document.querySelector('[data-collect]'); if (b && !b.disabled) b.form.requestSubmit(); return; }
    if (k === 'j') { e.preventDefault(); select(sel + 1); return; }
    if (k === 'k') { e.preventDefault(); select(sel - 1); return; }
    if (e.key === 'Enter' && sel >= 0) { const it = visible()[sel]; if (it) location.href = it.dataset.href; }
  });
})();

// Le favori se glisse dans la barre de favoris ; un clic ici ne ferait rien (et serait bloqué par la sécurité de la page).
document.querySelectorAll('[data-bookmarklet]').forEach((a) => a.addEventListener('click', (e) => {
  e.preventDefault();
  a.textContent = 'Fais-moi glisser dans ta barre de favoris';
}));

// Boutons longs (préparation d'un dossier…) : le libellé explique l'attente, le bouton ne peut pas être recliqué.
document.querySelectorAll('[data-busy]').forEach((b) => {
  b.form && b.form.addEventListener('submit', () => {
    setTimeout(() => { b.disabled = true; b.classList.remove('is-busy'); b.textContent = b.dataset.busy; }, 0);
  });
});

// Pré-remplissage en cours : recharge la fiche quand l'état change (fenêtre remplie, candidature confirmée…).
(function () {
  const box = document.querySelector('[data-watch-run]');
  if (!box) return;
  const initial = box.dataset.runState;
  const tick = async () => {
    try {
      const r = await fetch(`/offres/${box.dataset.watchRun}/formulaire/etat`, { cache: 'no-store' });
      const s = await r.json();
      if (s.state !== initial) { location.replace(location.pathname + '#envoi'); location.reload(); return; }
    } catch (e) { /* on réessaie */ }
    setTimeout(tick, 3000);
  };
  setTimeout(tick, 3000);
})();

// ---------- Formulaire du profil : éléments répétables, assistant pas à pas ----------
(function () {
  const form = document.querySelector('[data-pform]');
  if (!form) return;

  // Ajouter / retirer une formation, une expérience, un projet…
  form.querySelectorAll('[data-repeat]').forEach((box) => {
    const list = box.querySelector('[data-list]');
    const tpl = box.querySelector('[data-template]');
    const empty = box.querySelector('[data-empty]');
    let next = list.querySelectorAll('[data-item]').length;
    box.querySelector('[data-add]').addEventListener('click', () => {
      const html = tpl.innerHTML.replaceAll('__i__', String(next++));
      list.insertAdjacentHTML('beforeend', html);
      if (empty) empty.hidden = true;
      const added = list.lastElementChild;
      const first = added && added.querySelector('input:not([type=hidden]), textarea');
      if (first) first.focus();
    });
  });
  form.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-remove]');
    if (!btn) return;
    const card = btn.closest('[data-item]');
    if (card && confirm('Retirer cet élément ?')) card.remove();
  });
  // Le titre de la carte suit le premier champ saisi.
  form.addEventListener('input', (e) => {
    const card = e.target.closest('[data-item]');
    if (!card) return;
    const first = card.querySelector('.grid-f input:not([type=hidden])');
    if (e.target === first) card.querySelector('[data-item-title]').textContent = first.value || 'Nouvel élément';
  });

  // Zone : les champs « autre région » n'apparaissent que si on la choisit.
  const custom = form.querySelector('[data-zone-custom]');
  const syncZone = () => {
    const sel = form.querySelector('[data-zone]:checked');
    if (custom) custom.hidden = !sel || sel.value !== 'autre';
  };
  form.querySelectorAll('[data-zone]').forEach((r) => r.addEventListener('change', syncZone));
  syncZone();

  // Assistant : une étape à la fois.
  const steps = [...form.querySelectorAll('[data-step]')];
  const links = [...form.querySelectorAll('[data-step-link]')];
  const prev = form.querySelector('[data-prev]');
  const nextBtn = form.querySelector('[data-next]');
  const submit = form.querySelector('[data-submit]');
  const progress = form.querySelector('[data-progress]');
  const wizard = form.hasAttribute('data-wizard');
  let current = 0;
  const show = (i, scroll = true) => {
    current = Math.max(0, Math.min(steps.length - 1, i));
    if (wizard) {
      steps.forEach((s, k) => { s.hidden = k !== current; });
      prev.hidden = current === 0;
      nextBtn.hidden = current === steps.length - 1;
      submit.hidden = false;  // on peut enregistrer à toute étape
      submit.classList.toggle('btn--primary', current === steps.length - 1);
      progress.textContent = `Étape ${current + 1} sur ${steps.length}`;
      if (scroll) form.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    links.forEach((l, k) => l.classList.toggle('is-current', k === current));
  };
  if (wizard) {
    links.forEach((l, k) => l.addEventListener('click', (e) => { e.preventDefault(); show(k); }));
    prev.addEventListener('click', () => show(current - 1));
    nextBtn.addEventListener('click', () => {
      const bad = [...steps[current].querySelectorAll('input, select, textarea')].find((el) => !el.checkValidity());
      if (bad) { bad.reportValidity(); return; }
      show(current + 1);
    });
    // Champ invalide sur une étape cachée : on y retourne.
    form.addEventListener('invalid', (e) => {
      const d = e.target.closest('details'); if (d) d.open = true;
      const k = steps.findIndex((s) => s.contains(e.target));
      if (k >= 0 && k !== current) show(k);
    }, true);
    show(0, false);
  } else {
    form.addEventListener('invalid', (e) => { const d = e.target.closest('details'); if (d) d.open = true; }, true);
    // Mode édition : la navigation suit le défilement.
    const obs = new IntersectionObserver((entries) => {
      entries.forEach((en) => { if (en.isIntersecting) show(steps.indexOf(en.target)); });
    }, { rootMargin: '-30% 0px -60% 0px' });
    steps.forEach((s) => obs.observe(s));
    // Prévient si on quitte la page avec des modifications non enregistrées.
    let dirty = false;
    form.addEventListener('input', () => { dirty = true; });
    form.addEventListener('submit', () => { dirty = false; });
    window.addEventListener('beforeunload', (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  }

  // Domaine choisi : propose les intitulés correspondants si la liste n'a pas été modifiée.
  const domain = form.querySelector('[data-domain]');
  const titles = form.querySelector('textarea[name="crit.intitules"]');
  if (domain && titles) {
    const presets = JSON.parse(document.getElementById('domain-presets').textContent);
    let touched = false;
    titles.addEventListener('input', () => { touched = true; });
    domain.addEventListener('change', () => {
      const list = presets[domain.value];
      if (!touched && list) titles.value = list.join('\n');
    });
  }
})();

// Fichier choisi dans une zone d'import : on affiche son nom.
document.querySelectorAll('.drop input[type=file]').forEach((inp) => {
  inp.addEventListener('change', () => {
    const box = inp.closest('.drop');
    const name = inp.files[0] ? inp.files[0].name : '';
    box.classList.toggle('has-file', !!name);
    const small = box.querySelector('.muted');
    if (small && name) small.textContent = name;
  });
});

// ---------- Tableau des candidatures : glisser-déposer, ou menu « Déplacer » ----------
(function () {
  const board = document.querySelector('[data-board]');
  if (!board) return;
  const move = (oid, lane) => {
    const f = document.createElement('form');
    f.method = 'post'; f.action = '/candidatures/deplacer';
    for (const [k, v] of [['oid', oid], ['colonne', lane]]) {
      const i = document.createElement('input'); i.type = 'hidden'; i.name = k; i.value = v; f.appendChild(i);
    }
    document.body.appendChild(f); f.submit();
  };
  board.querySelectorAll('[data-autosubmit-move]').forEach((s) => s.addEventListener('change', () => { if (s.value) s.form.submit(); }));
  let dragged = null;
  board.addEventListener('dragstart', (e) => {
    const card = e.target.closest('[data-card]');
    if (!card) return;
    dragged = card; card.classList.add('is-drag');
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', card.dataset.card);
  });
  board.addEventListener('dragend', () => {
    if (dragged) dragged.classList.remove('is-drag');
    dragged = null;
    board.querySelectorAll('.is-over').forEach((l) => l.classList.remove('is-over'));
  });
  board.querySelectorAll('[data-lane]').forEach((lane) => {
    lane.addEventListener('dragover', (e) => {
      if (!dragged || !lane.hasAttribute('data-droppable') || lane.contains(dragged)) return;
      e.preventDefault(); lane.classList.add('is-over');
    });
    lane.addEventListener('dragleave', () => lane.classList.remove('is-over'));
    lane.addEventListener('drop', (e) => {
      e.preventDefault(); lane.classList.remove('is-over');
      if (dragged && lane.hasAttribute('data-droppable') && !lane.contains(dragged)) {
        lane.querySelector('.lane__list').prepend(dragged);
        move(dragged.dataset.card, lane.dataset.lane);
      }
    });
  });
  board.querySelectorAll('[data-ring]').forEach((el) => el.style.setProperty('--v', el.dataset.ring));
})();

// ---------- Notifications (toasts) ----------
const toast = (() => {
  const box = document.querySelector('[data-toasts]');
  const close = (el) => { el.classList.add('is-leaving'); setTimeout(() => el.remove(), 200); };
  const wire = (el) => {
    const b = el.querySelector('[data-toast-close]');
    if (b) b.addEventListener('click', () => close(el));
    if (el.hasAttribute('data-autoclose')) setTimeout(() => el.isConnected && close(el), 6000);
  };
  if (box) box.querySelectorAll('[data-toast]').forEach(wire);
  // Le message est affiché : on le retire de l'adresse pour qu'il ne revienne pas au rechargement.
  const u = new URL(location.href);
  if (['ok', 'info', 'err'].some((k) => u.searchParams.has(k))) {
    ['ok', 'info', 'err'].forEach((k) => u.searchParams.delete(k));
    history.replaceState(null, '', u.pathname + (u.search ? u.search : '') + u.hash);
  }
  const icon = (n) => `<svg class="i" aria-hidden="true"><use href="#i-${n}"/></svg>`;
  return (msg, kind = 'ok', action) => {
    if (!box) return;
    const el = document.createElement('div');
    el.className = `toast toast--${kind}`;
    el.setAttribute('role', kind === 'err' ? 'alert' : 'status');
    if (kind !== 'err') el.setAttribute('data-autoclose', '');
    el.innerHTML = `${icon(kind === 'ok' ? 'check' : kind === 'err' ? 'alert' : 'info')}<span></span>`
      + (action ? '<button type="button" class="toast__action"></button>' : '')
      + `<button type="button" class="toast__close" data-toast-close aria-label="Fermer">${icon('x')}</button>`;
    el.querySelector('span').textContent = msg;
    if (action) {
      const a = el.querySelector('.toast__action');
      a.textContent = action.label;
      a.addEventListener('click', () => { action.run(); close(el); });
    }
    box.appendChild(el);
    wire(el);
  };
})();

// ---------- Boutons : indicateur de chargement pendant l'envoi d'un formulaire ----------
document.addEventListener('submit', (e) => {
  const f = e.target;
  if (e.defaultPrevented || f.hasAttribute('data-tri')) return;
  const b = e.submitter || f.querySelector('button[type=submit], button:not([type])');
  if (b && b.classList.contains('btn')) { b.classList.add('is-busy'); b.setAttribute('aria-busy', 'true'); }
});
window.addEventListener('pageshow', () => document.querySelectorAll('.is-busy').forEach((b) => b.classList.remove('is-busy')));

// ---------- Tri rapide des offres : Garder / Pas pour moi, sans rechargement ----------
(function () {
  const post = async (oid, action) => {
    const body = new FormData(); body.append('action', action);
    const r = await fetch(`/offres/${oid}/tri`, { method: 'POST', body, headers: { Accept: 'application/json' } });
    if (!r.ok) throw new Error(String(r.status));
    return r.json();
  };
  const onList = () => location.pathname === '/offres' || location.pathname === '/';
  document.addEventListener('submit', async (e) => {
    const f = e.target.closest('[data-tri]');
    if (!f) return;
    e.preventDefault();
    const card = f.closest('[data-offer]');
    const oid = card ? card.dataset.id : f.action.match(/offres\/(\d+)/)[1];
    const action = f.querySelector('[name=action]').value;
    try {
      const res = await post(oid, action);
      if (!res.ok) { toast(res.message, 'info'); return; }
      const btn = f.querySelector('.tri');
      if (action === 'ecarter' && card) {
        card.classList.add('is-gone');
        setTimeout(() => { card.hidden = true; }, 240);
        toast('Offre écartée.', 'ok', { label: 'Annuler', run: async () => { await post(oid, 'annuler'); card.hidden = false; card.classList.remove('is-gone'); } });
      } else if (action === 'garder' || action === 'annuler') {
        const kept = res.status === 'Sélectionnée';
        if (btn) { btn.setAttribute('aria-pressed', kept ? 'true' : 'false'); btn.title = kept ? 'Ne plus garder' : 'Garder cette offre'; }
        f.querySelector('[name=action]').value = kept ? 'annuler' : 'garder';
        const st = card && card.querySelector('.ocard__status'); if (st) st.textContent = kept ? 'Gardée' : 'À regarder';
        toast(kept ? 'Offre gardée : elle passera en priorité.' : 'Offre retirée de tes offres gardées.', 'ok');
      }
    } catch (err) {
      toast("L'action n'a pas abouti. Recharge la page et réessaie.", 'err');
    }
  });
  // Raccourcis G (garder) et X (écarter) sur l'offre sélectionnée au clavier.
  document.addEventListener('keydown', (e) => {
    if (!onList() || e.ctrlKey || e.metaKey || e.altKey || e.target.matches('input, textarea, select')) return;
    const sel = document.querySelector('[data-offer].is-sel');
    if (!sel) return;
    const k = e.key.toLowerCase();
    const which = k === 'x' ? 'ecarter' : (k === 'g' ? null : undefined);
    if (which === undefined) return;
    const forms = sel.querySelectorAll('[data-tri]');
    const f = which ? forms[1] : forms[0];
    if (f) { e.preventDefault(); e.stopImmediatePropagation(); f.requestSubmit(); }
  }, true);
})();
document.querySelectorAll('[data-meter]').forEach((el) => requestAnimationFrame(() => el.style.setProperty('--w', `${el.dataset.meter}%`)));
