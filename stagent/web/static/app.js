// Pendant une recherche, vérifie l'état toutes les 4 s et recharge la page à la fin.
(function () {
  const btn = document.querySelector('[data-collect]');
  if (!btn || !btn.disabled) return;
  const tick = async () => {
    try {
      const r = await fetch('/etat', { cache: 'no-store' });
      const s = await r.json();
      if (!s.running) { location.replace(location.pathname); return; }
    } catch (e) { /* serveur arrêté : on réessaie */ }
    setTimeout(tick, 4000);
  };
  setTimeout(tick, 4000);
})();

// Boutons longs (préparation d'un dossier) : désactivés pendant le traitement.
document.querySelectorAll('[data-busy]').forEach((b) => {
  b.form && b.form.addEventListener('submit', () => { b.disabled = true; b.textContent = b.dataset.busy; });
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
  const show = (i) => {
    current = Math.max(0, Math.min(steps.length - 1, i));
    if (wizard) {
      steps.forEach((s, k) => { s.hidden = k !== current; });
      prev.hidden = current === 0;
      nextBtn.hidden = current === steps.length - 1;
      submit.hidden = false;  // on peut enregistrer à toute étape
      submit.classList.toggle('btn--primary', current === steps.length - 1);
      progress.textContent = `Étape ${current + 1} sur ${steps.length}`;
      form.scrollIntoView({ behavior: 'smooth', block: 'start' });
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
      const k = steps.findIndex((s) => s.contains(e.target));
      if (k >= 0 && k !== current) show(k);
    }, true);
    show(0);
  } else {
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
