// Analyse d'un formulaire de candidature : champs, libellés, obligatoires, CAPTCHA, connexion.
// Ne modifie rien sur la page, à part un attribut data-agent-id pour retrouver chaque champ.
() => {
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim().slice(0, 300);
  const textOf = (id) => { const el = id && document.getElementById(id); return el ? clean(el.innerText || el.textContent) : ''; };
  const labelFor = (el) => {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && clean(l.innerText)) return clean(l.innerText);
    }
    const anc = el.closest('label');
    if (anc && clean(anc.innerText)) return clean(anc.innerText);
    if (el.getAttribute('aria-labelledby')) {
      const t = el.getAttribute('aria-labelledby').split(/\s+/).map(textOf).join(' ');
      if (clean(t)) return clean(t);
    }
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    // Libellé posé juste avant le champ dans le même bloc (cas fréquent des formulaires React).
    let box = el.parentElement;
    for (let i = 0; i < 4 && box; i++, box = box.parentElement) {
      const controls = [...box.querySelectorAll('input, textarea, select')].filter((c) => c.type !== 'hidden');
      if (controls.length > 1) break; // bloc partagé avec d'autres champs : libellé ambigu
      const lab = box.querySelector('label, legend, .label, [class*="label"], [class*="question"]');
      if (lab && !lab.contains(el) && clean(lab.innerText)) return clean(lab.innerText);
    }
    return clean(el.getAttribute('placeholder') || el.getAttribute('name') || '');
  };
  const isRequired = (el, label) =>
    el.required || el.getAttribute('aria-required') === 'true' || /\*\s*$|\*\s*\(|\(obligatoire\)|\(required\)/i.test(label);

  let n = 0;
  const fields = [];
  const radios = {};
  const els = document.querySelectorAll('input, textarea, select');
  for (const el of els) {
    const type = (el.getAttribute('type') || (el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea' : 'text')).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
    if (type !== 'file' && !visible(el)) continue;
    if (el.disabled || el.readOnly) continue;
    const id = el.dataset.agentId || `a${n++}`;
    el.dataset.agentId = id;
    if (type === 'radio') {
      const name = el.name || id;
      const g = radios[name] || (radios[name] = { ids: [], options: [], el });
      g.ids.push(id);
      g.options.push(labelFor(el));
      continue;
    }
    let label = labelFor(el);
    if (type === 'file' && !label) {
      const box = el.closest('div, fieldset, section');
      label = box ? clean(box.innerText).slice(0, 120) : '';
    }
    fields.push({
      agent_id: id, tag: el.tagName.toLowerCase(), type, label: label.replace(/\s*\*\s*$/, ''), required: isRequired(el, label),
      options: el.tagName === 'SELECT' ? [...el.options].map((o) => clean(o.textContent)) : [],
      maxlength: el.maxLength > 0 ? el.maxLength : null,
    });
  }
  for (const [name, g] of Object.entries(radios)) {
    const fs = g.el.closest('fieldset');
    const legend = fs && fs.querySelector('legend');
    let label = legend ? clean(legend.innerText) : '';
    if (!label) {
      let box = g.el.parentElement;
      for (let i = 0; i < 5 && box && !label; i++, box = box.parentElement) {
        const q = box.querySelector('label:not(:has(input)), [class*="question"], [class*="label"]');
        if (q && clean(q.innerText) && !g.options.includes(clean(q.innerText))) label = clean(q.innerText);
      }
    }
    fields.push({ agent_id: g.ids[0], tag: 'input', type: 'radio', label: (label || name).replace(/\s*\*\s*$/, ''), required: g.el.required || /\*/.test(label),
                  options: g.options, option_ids: g.ids });
  }
  const html = document.documentElement.innerHTML;
  const captcha = /hcaptcha|h-captcha|recaptcha|g-recaptcha|turnstile|challenges\.cloudflare|arkoselabs|funcaptcha|friendlycaptcha/i.test(html);
  const login = !!document.querySelector('input[type="password"]');
  const submits = [...document.querySelectorAll('button, input[type="submit"]')].filter((b) =>
    visible(b) && (b.type === 'submit' || /^(submit|envoyer|postuler|apply|soumettre|send application|submit application|envoyer ma candidature|valider ma candidature)/i.test(clean(b.innerText || b.value))));
  submits.forEach((b, i) => { b.dataset.agentSubmit = String(i); });
  return { fields, captcha, login, submit_count: submits.length, title: document.title, url: location.href };
}
