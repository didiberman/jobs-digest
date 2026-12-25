  const html = document.documentElement, mobile = matchMedia('(max-width: 900px)');
  const toggle = $('#toggle-nav'), sidebar = $('#sidebar');
  function preference(key, value) {
    html.dataset[key] = value;
    if (key === 'theme') syncTheme();
    try { localStorage.setItem('digest.' + key, value); } catch {}
  }
  function menu(open) {
    document.body.classList.toggle('drawer', open);
    sidebar.inert = mobile.matches && !open;
    $('main').inert = $('.top').inert = open;
    toggle.setAttribute('aria-expanded', mobile.matches ? open : html.dataset.rail !== 'small');
    if (open) $('#close-nav').focus();
  }
  function closeMenu() {
    if (!document.body.classList.contains('drawer')) return;
    menu(false);
    toggle.focus();
  }
  toggle.onclick = () => {
    if (!mobile.matches) preference('rail', html.dataset.rail === 'small' ? '' : 'small');
    menu(mobile.matches);
  };
  $('#shade').onclick = $('#close-nav').onclick = closeMenu;
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeMenu(); });
  mobile.addEventListener('change', () => menu(false));
  menu(false);

  const appearance = $('#appearance');
  $('#appearance-button').onclick = () => { closeMenu(); appearance.showModal(); };
  function reflectPreferences() {
    for (const b of $$('[data-pref]')) {
      const key = b.dataset.pref;
      b.setAttribute('aria-pressed', b.value === (html.dataset[key] || (key === 'theme' ? 'system' : 'comfortable')));
    }
  }
  for (const b of $$('[data-pref]')) b.onclick = () => {
    preference(b.dataset.pref, b.value);
    reflectPreferences();
  };
  reflectPreferences();

  function animateTotals() {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    for (const el of $$('[data-counter]')) {
      const total = Number(el.textContent);
      el.removeAttribute('data-counter');
      const start = performance.now();
      function tick(now) {
        const fraction = Math.max(0, Math.min(1, (now - start) / 420));
        el.textContent = Math.round(total * (1 - (1 - fraction) ** 3)).toLocaleString('en');
        if (fraction < 1) requestAnimationFrame(tick);
      }
      requestAnimationFrame(tick);
    }
  }

  // Check only while a requested search is pending. Never reload over an edit.
  const activity = $('#activity');
  if (activity) {
    async function checkRun() {
      if (!document.hidden) {
        try {
          const res = await fetch('/app/run-status', {redirect: 'error'});
          if (!res.ok) throw new Error();
          const {result} = await res.json();
          if (result === 'requested' || result === 'running') {
            activity.textContent = result === 'running' ? 'Running' : 'Run requested';
          } else {
            const update = $('#run-update');
            const failed = result === 'failed' || result === 'partial';
            update.hidden = false;
            update.classList.add(failed ? 'error' : 'ok');
            $('span', update).textContent = ({failed:'Run failed.', partial:'Partial results available.',
              successful:'Your new digest is ready.'})[result] || 'Search ended. Check Runs for details.';
            activity.hidden = true;
            const resultLabel = $('#tab-overview [data-result]');
            if (resultLabel) resultLabel.textContent = 'Last run · ' + (result || 'finished');
            // Keep the run action disabled until fresh state tells us whether delivery needs retrying.
            const runButton = $('[action="/app/run"] button');
            runButton.textContent = 'Refresh';
            runButton.type = 'button';
            runButton.onclick = () => location.reload();
            runButton.disabled = false;
            return;
          }
        } catch { activity.textContent = 'Reconnecting…'; }
      }
      setTimeout(checkRun, 15000);
    }
    setTimeout(checkRun, 15000);
  }
