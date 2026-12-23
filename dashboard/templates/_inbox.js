  // Review actions share the existing authenticated session and CSRF protection.
  (function () {
    const panel = $('#tab-leads'), rows = $$('.job-row'), folders = $$('[data-folder]');
    const query = $('#job-query'), verify = $('#verify-only'), undo = $('#undo-move');
    const actions = $('#job-actions'), content = $('#job-content'), notice = $('#job-notice');
    const history = [];
    let selected = rows.find(row => row.dataset.id === panel.dataset.position);
    let folder = selected?.dataset.status || 'inbox', visible = [], pending = false, timer;

    function display(row) {
      selected = row;
      const i = visible.indexOf(row);
      $('#job-position').textContent = row ? (i + 1) + ' of ' + visible.length : '0 jobs';
      $('#job-prev').disabled = i <= 0;
      $('#job-next').disabled = !row || i === visible.length - 1;
      rows.forEach(el => el.setAttribute('aria-current', el === row ? 'true' : 'false'));
      actions.hidden = !row;
      document.dispatchEvent(new CustomEvent('job-shown', {detail: row ? row.dataset.id : ''}));
      if (!row) {
        const empty = document.createElement('div');
        empty.className = 'empty';
        empty.textContent = query.value || verify.checked ? 'No matching jobs. Clear your search or filters.'
          : folder === 'inbox' ? 'Nothing left to review. New jobs will appear after the next search.'
          : 'No jobs in this folder yet.';
        content.replaceChildren(empty);
        return;
      }
      const template = document.getElementById('job-' + row.dataset.id);
      content.replaceChildren(template.content.cloneNode(true));
      content.scrollTop = 0;
      const link = $('#open-ad');
      link.hidden = !template.dataset.link;
      link.href = template.dataset.link;
      $$('[data-move]').forEach(button => button.hidden = button.dataset.move === folder);
      const list = $('#job-list'), rect = row.getBoundingClientRect(), box = list.getBoundingClientRect();
      if (rect.bottom > box.bottom) list.scrollTop += rect.bottom - box.bottom;
      else if (rect.top < box.top) list.scrollTop += rect.top - box.top;
    }

    function filter(preferred) {
      const term = query.value.trim().toLowerCase();
      const matches = rows.filter(row => (!verify.checked || row.dataset.verify === '1') && row.dataset.search.includes(term));
      folders.forEach(button => {
        button.setAttribute('aria-pressed', button.dataset.folder === folder);
        $('span', button).textContent = matches.filter(row => row.dataset.status === button.dataset.folder).length;
      });
      $('#inbox-count').textContent = rows.filter(row => row.dataset.status === 'inbox').length;
      visible = matches.filter(row => row.dataset.status === folder);
      const included = new Set(visible);
      rows.forEach(row => row.hidden = !included.has(row));
      display(included.has(preferred) ? preferred : visible[0]);
    }

    async function persist(row, target) {
      const body = new URLSearchParams({csrf: {{ csrf|tojson }}, id: row.dataset.id,
        previous: row.dataset.status, folder: target});
      const res = await fetch('/app/inbox', {method: 'POST', body, redirect: 'error'});
      if (res.status === 409) throw new Error('Inbox changed on another device. Reload before continuing.');
      if (!res.ok || !(await res.json()).ok) throw new Error('Could not save. Reload and try again.');
    }

    function remember() {
      clearTimeout(timer);
      if (!selected) return;
      const row = selected;
      timer = setTimeout(() => persist(row, 'position').catch(() => {
        if (row === selected && !pending) notice.textContent = 'Could not sync your reading position.';
      }), 700);
    }

    async function change(row, target, reverting = false) {
      if (pending || !row || row.dataset.status === target) return;
      clearTimeout(timer);
      const previous = row.dataset.status;
      const i = visible.indexOf(row), next = visible[i + 1] || visible[i - 1];
      pending = true;
      notice.textContent = 'Saving…';
      undo.disabled = true;
      $$('[data-move]').forEach(button => button.disabled = true);
      try {
        await persist(row, target);
        row.dataset.status = target;
        if (reverting) {
          history.pop();
          folder = target;
          query.value = '';
          verify.checked = false;
          filter(row);
        } else {
          history.push({row, previous});
          filter(selected === row ? next : selected);
        }
        notice.textContent = reverting ? 'Last change undone.' : $('strong', row).textContent + ' · ' +
          ({saved:'Saved', applied:'Applied', passed:'Irrelevant, won’t come back', inbox:'Restored'})[target];
        undo.hidden = history.length === 0;
        remember();
      } catch (error) {
        notice.textContent = error instanceof TypeError ? 'Could not confirm the change. Reload to check.' : error.message;
      } finally {
        pending = false;
        undo.disabled = false;
        $$('[data-move]').forEach(button => button.disabled = false);
      }
    }

    function step(delta) {
      const row = visible[visible.indexOf(selected) + delta];
      if (row) {
        const focusList = document.activeElement.matches('.job-row');
        display(row);
        if (focusList) row.focus({preventScroll: true});
        remember();
      }
    }
    folders.forEach(button => button.onclick = () => { folder = button.dataset.folder; filter(); remember(); });
    rows.forEach(row => row.onclick = () => { display(row); remember(); });
    query.oninput = verify.onchange = () => { filter(selected); remember(); };
    $('#job-prev').onclick = () => step(-1);
    $('#job-next').onclick = () => step(1);
    $$('[data-move]').forEach(button => button.onclick = () => change(selected, button.dataset.move));
    undo.onclick = () => {
      const last = history[history.length - 1];
      if (last) change(last.row, last.previous, true);
    };
    document.addEventListener('keydown', event => {
      if (panel.hidden || event.repeat || event.metaKey || event.ctrlKey || event.altKey ||
          event.target.matches('input,textarea,select,[contenteditable]')) return;
      switch (event.key.toLowerCase()) {
        case 'j': step(1); break;
        case 'k': step(-1); break;
        case 's': change(selected, 'saved'); break;
        case 'x': change(selected, 'passed'); break;
      }
    });
    filter(selected);
  })();
