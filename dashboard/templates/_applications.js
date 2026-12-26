  /* ---- CV & applications ---- */
  (function () {
    const root = $('#tab-applications'), home = $('#app-home'), detail = $('#app-detail'), notice = $('#app-notice');
    const base = '/app/applications', csrf = {{ csrf|tojson }};
    let data = null, record = null, shown = 'cv', picked = null, working = false, back = false;

    function el(tag, props, ...kids) {
      const node = document.createElement(tag);
      Object.entries(props || {}).forEach(([k, v]) => {
        if (k === 'on') node.onclick = v; else if (k in node && k !== 'list') node[k] = v; else node.setAttribute(k, v);
      });
      node.append(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
      return node;
    }
    function say(text, good) {
      notice.hidden = !text; notice.textContent = text || ''; notice.className = 'toast ' + (good ? 'ok' : 'error');
      if (text && notice.getBoundingClientRect().top < 110) notice.scrollIntoView({block: 'center'});
    }
    async function call(path, fields) {
      const options = {redirect: 'error'};
      if (fields) {
        options.method = 'POST';
        options.body = new FormData();
        options.body.append('csrf', csrf);
        Object.entries(fields).forEach(([k, v]) => options.body.append(k, v));
      }
      let res;
      try { res = await fetch(base + path, options); } catch (e) { throw new Error('No connection, or you were signed out. Reload the page.'); }
      const type = res.headers.get('content-type') || '';
      const body = type.includes('json') ? await res.json() : {};
      if (res.status === 413) throw new Error('That file is over 5 MB.');
      if (!res.ok) throw new Error(body.error || 'Something went wrong (' + res.status + '). Reload and try again.');
      return body;
    }
    const days = iso => new Date(iso).toLocaleDateString('en-GB', {day: 'numeric', month: 'short'});

    /* documents */
    $$('.doc', root).forEach(card => {
      const kind = card.dataset.doc, input = $('input[type=file]', card), form = $('[data-paste]', card), busy = $('[data-busy]', card);
      async function send(fields) {
        if (working) return;
        working = true; say('');
        busy.hidden = false; busy.textContent = kind === 'cv' ? 'Reading your CV, about 15 seconds…' : 'Saving…';
        $$('button', card).forEach(b => b.disabled = true);
        try { await call('/' + kind, fields); form.hidden = true; await refresh(); }
        catch (e) { say(e.message); }
        finally { working = false; busy.hidden = true; input.value = ''; $$('button', card).forEach(b => b.disabled = false); }
      }
      $$('[data-pick]', card).forEach(b => b.onclick = () => input.click());
      input.onchange = () => input.files[0] && send({file: input.files[0]});
      card.ondragover = e => { e.preventDefault(); card.classList.add('over'); };
      card.ondragleave = () => card.classList.remove('over');
      card.ondrop = e => { e.preventDefault(); card.classList.remove('over'); if (e.dataTransfer.files[0]) send({file: e.dataTransfer.files[0]}); };
      $$('[data-text]', card).forEach(b => b.onclick = () => { form.hidden = false; form.text.value = (data[kind] || {}).text || ''; form.text.focus(); });
      $('[data-cancel]', card).onclick = () => { form.hidden = true; };
      form.onsubmit = e => { e.preventDefault(); send({text: form.text.value}); };
      $('[data-forget]', card).onclick = async () => {
        if (!confirm(kind === 'cv' ? 'Delete your CV? Finished applications stay.' : 'Delete the letter template?')) return;
        try { await call('/forget', {what: kind}); await refresh(); } catch (e) { say(e.message); }
      };
    });
    $('#app-forget').onclick = async () => {
      if (!confirm('Delete your CV, letter template and every application here? This cannot be undone.')) return;
      try { await call('/forget', {what: 'all'}); await refresh(); say('Everything in this section was deleted.', true); } catch (e) { say(e.message); }
    };

    async function refresh() {
      data = await call('/data');
      $$('.doc', root).forEach(card => {
        const doc = data[card.dataset.doc];
        $('[data-has]', card).hidden = !doc; $('[data-none]', card).hidden = !!doc;
        if (!doc) return;
        $('.doc-file', card).textContent = doc.file;
        $('.doc-info', card).textContent = 'Added ' + days(doc.at) + (doc.facts ? ' · ' + doc.facts + ' facts, ' + doc.roles.length + ' jobs: ' + doc.roles.join('; ') : '');
        const missed = $('.doc-missed', card);
        missed.hidden = !(doc.missed || []).length;
        if (!missed.hidden) {
          $('summary', missed).textContent = doc.missed.length + ' line' + (doc.missed.length > 1 ? 's' : '') + ' could not be placed and won\'t be used';
          $('ul', missed).replaceChildren(...doc.missed.map(m => el('li', {textContent: m})));
        }
      });
      $('#app-tip').hidden = !data.cv;
      $('#app-list-card').hidden = !data.items.length;
      $('#app-list').replaceChildren(...data.items.map(i => el('div', {className: 'app-row'},
        el('div', {style: 'flex:1;min-width:0'}, el('button', {className: 'linkish', type: 'button', textContent: i.title, on: () => open(i.id)}),
          el('div', {className: 'hint', textContent: [i.company, days(i.at), i.status === 'ready' ? '' : 'not finished'].filter(Boolean).join(' · ')})),
        i.status === 'ready' && el('a', {className: 'btn', href: base + '/' + i.id + '/both.pdf?download', textContent: 'PDF'}),
        el('button', {className: 'ghost', type: 'button', textContent: 'Delete', on: async () => {
          if (!confirm('Delete this application?')) return;
          try { await call('/' + i.id + '/delete', {}); await refresh(); } catch (e) { say(e.message); }
        }}))));
      bar();
    }

    /* writing, then checking: two requests, so neither runs into the proxy's time limit */
    async function make(fields, tell) {
      tell('Reading the ad and writing…');
      const {id} = await call('/new', fields);
      return finish(id, 'new', tell);
    }
    async function finish(id, status, tell) {
      if (status === 'new') { tell('Reading the ad and writing…'); await call('/' + id + '/write', {}); }
      tell('Checking every line against your CV…');
      return call('/' + id + '/check', {});
    }

    /* on the job ad in the inbox */
    const strip = $('#tailor-bar'), button = $('#tailor-job'), runs = {}, asking = new Set();
    let current = ($('.job-row[aria-current=true]') || {dataset: {}}).dataset.id || '';
    document.addEventListener('job-shown', e => { current = e.detail; bar(); });
    const hasAd = id => $('.job-row[data-id="' + id + '"]').dataset.ad === '1';
    async function tailor(id, ad) {
      if (runs[id] && runs[id].text) return;
      asking.delete(id);
      const tell = text => { runs[id] = {text}; bar(); };
      try { await make({job: id, ad: ad || ''}, tell); delete runs[id]; }
      catch (e) { runs[id] = {error: e.message}; }
      await refresh().catch(() => bar());
    }
    button.onclick = () => {
      if (!data || !data.cv) { location.hash = 'applications'; say('Add your CV here first. Then press Tailor CV on the job.'); return; }
      if (hasAd(current)) tailor(current); else { asking.add(current); bar(); $('textarea', strip).focus(); }
    };
    function bar() {
      const run = runs[current], done = data && current && data.items.find(i => i.job === current && i.status === 'ready');
      button.disabled = !!(run && run.text);
      $('span', button).textContent = done ? 'Tailor again' : 'Tailor CV';
      let parts = [];
      if (run && run.text) parts = [el('div', {className: 'busy', textContent: run.text + ' You can keep browsing.'})];
      else if (asking.has(current)) {
        const id = current, box = el('textarea', {'aria-label': 'Job ad', placeholder: 'Paste the whole ad'});
        parts = ['The job board didn\'t give us the full ad. Open it, copy the text and paste it here.', box,
          el('div', {className: 'row'}, el('button', {type: 'button', className: 'primary', textContent: 'Tailor CV and letter', on: () => tailor(id, box.value)}),
            el('button', {type: 'button', className: 'ghost', textContent: 'Cancel', on: () => { asking.delete(id); bar(); }}))];
      } else if (run && run.error) parts = [el('span', {className: 'err', textContent: run.error})];
      else if (done) parts = [el('div', {className: 'row'}, el('b', {textContent: 'Tailored ' + days(done.at)}), el('span', {className: 'spacer'}),
        pdf(done.id, 'cv', 'CV'), pdf(done.id, 'letter', 'Letter'), pdf(done.id, 'both', 'Both in one PDF'),
        el('button', {type: 'button', textContent: 'Review and edit', on: () => { location.hash = 'applications'; open(done.id, true); }}))];
      strip.hidden = !parts.length;
      strip.replaceChildren(...parts);
    }
    const pdf = (id, which, label) => el('a', {className: 'btn', href: base + '/' + id + '/' + which + '.pdf?download', textContent: label});

    /* an ad from somewhere else */
    const form = $('#app-new'), progress = $('#app-progress');
    async function busyRun(work) {
      if (working) return;
      working = true; say(''); $('#app-go').disabled = true; progress.hidden = false;
      try { await work(text => { progress.textContent = text; }); } catch (e) { say(e.message); }
      finally { working = false; progress.hidden = true; $('#app-go').disabled = false; await refresh().catch(() => {}); }
    }
    form.onsubmit = e => {
      e.preventDefault();
      if (!data || !data.cv) { say('Add your CV first.'); return; }
      busyRun(async tell => { render(await make({title: form.title.value, company: form.company.value, ad: form.ad.value}, tell)); form.reset(); });
    };

    /* one application */
    async function open(id, fromJob) {
      if (working) return;
      back = !!fromJob;
      try {
        say('');
        const got = await call('/' + id);
        if (got.status === 'ready') render(got); else { say('Finishing this one…', true); busyRun(async tell => render(await finish(id, got.status, tell))); }
      } catch (e) { say(e.message); }
    }
    function close() { record = null; detail.hidden = true; home.hidden = false; }
    function render(next) {
      if (!record || record.id !== next.id) { shown = 'cv'; picked = null; window.scrollTo(0, 0); }
      record = next; home.hidden = true; detail.hidden = false;
      const d = record.draft, cv = d.cv, all = [...cv.summary, ...cv.roles.flatMap(r => r.lines), ...cv.projects, ...d.letter.paragraphs.flat()];
      const count = s => all.filter(l => l.state === s).length, gaps = d.requirements.filter(q => !q.evidence.length);
      detail.replaceChildren(
        el('div', {}, el('button', {className: 'ghost', type: 'button', textContent: back ? '← Back to the job' : '← Back', on: () => { close(); if (back) location.hash = 'leads'; refresh().catch(e => say(e.message)); }})),
        el('div', {className: 'card'},
          el('div', {className: 'row'}, el('div', {style: 'flex:1;min-width:200px'}, el('h1', {className: 'app-title', textContent: record.job.title}),
              el('div', {className: 'muted', textContent: record.job.company})),
            pdf(record.id, 'cv', 'CV'), pdf(record.id, 'letter', 'Letter'), pdf(record.id, 'both', 'Both in one PDF')),
          el('div', {className: 'legend', style: 'margin-top:14px'},
            el('span', {}, el('i', {style: 'background:var(--ok)'}), count('checked') + ' lines traced and checked'),
            count('original') > 0 && el('span', {}, el('i', {style: 'background:var(--faint)'}), count('original') + ' in your CV\'s own words'),
            count('edited') > 0 && el('span', {}, el('i', {style: 'background:var(--warn)'}), count('edited') + ' edited by you, not checked'),
            (d.removed || []).length > 0 && el('span', {textContent: d.removed.length + ' left out by the checker'}),
            record.cost > 0 && el('span', {textContent: 'Cost $' + record.cost.toFixed(3)}))),
        el('div', {className: 'folders', role: 'group', 'aria-label': 'Document'},
          ...[['cv', 'CV'], ['letter', 'Cover letter'], ['match', 'Match (' + (d.requirements.length - gaps.length) + ' of ' + d.requirements.length + ')']].map(([k, label]) =>
            el('button', {type: 'button', textContent: label, 'aria-pressed': String(shown === k), on: () => { shown = k; picked = null; render(record); }}))),
        shown === 'match' ? match(d) : el('div', {className: 'app-grid'},
          el('div', {className: 'card paper'}, shown === 'cv' ? cvPaper() : letterPaper()), el('div', {className: 'card proof', id: 'app-proof'}, proof())));
    }
    function row(l) {
      return el('button', {type: 'button', className: 'pline ' + l.state, 'aria-pressed': String(picked === l.id), textContent: l.text,
        on: () => { picked = l.id; render(record); if (innerWidth <= 900) $('#app-proof').scrollIntoView({block: 'center'}); }});
    }
    function unused(ids) {
      return ids.length ? el('details', {className: 'unused'}, el('summary', {textContent: ids.length + ' left out of this version'}),
        ...ids.map(id => el('div', {}, el('button', {type: 'button', textContent: 'Add', on: () => change('add', id)}), record.facts[id]))) : null;
    }
    function cvPaper() {
      const cv = record.draft.cv, heading = kind => (record.sections.find(s => s.kind === kind) || {heading: kind}).heading, hidden = cv.hidden || [];
      return [el('h2', {textContent: record.name}), el('div', {className: 'headline', textContent: record.headline}),
        cv.summary.length ? [el('h3', {textContent: heading('summary')}), ...cv.summary.map(row)] : null,
        el('h3', {textContent: heading('skills')}),
        ...cv.skills.map(g => el('div', {className: 'pline fixed'}, el('b', {textContent: g.group ? g.group + ': ' : ''}), g.items.map(i => record.facts[i]).join(', '))),
        el('h3', {textContent: heading('experience')}),
        ...record.roles.flatMap((r, i) => [el('div', {className: 'role'}, el('b', {textContent: r.title || r.company}), el('span', {textContent: [r.title ? r.company : '', r.dates].filter(Boolean).map(t => ' | ' + t).join('')})),
          ...cv.roles[i].lines.map(row), unused(record.unused[r.id])]),
        cv.projects.length || record.unused.projects.length ? [el('h3', {textContent: heading('projects')}), ...cv.projects.map(row), unused(record.unused.projects)] : null,
        ...record.fixed.flatMap(f => [el('h3', {textContent: f.heading}), ...f.ids.map(id => el('button', {type: 'button', className: 'pline fixed' + (hidden.includes(id) ? ' off' : ''),
          'aria-pressed': String(picked === id), textContent: record.facts[id], on: () => { picked = id; render(record); }}))])].flat();
    }
    function letterPaper() {
      return [el('p', {textContent: record.greeting}), ...record.draft.letter.paragraphs.map(p => el('div', {className: 'para'}, ...p.map(row))),
        el('p', {}, 'Kind regards,', el('br'), record.name)];
    }
    function proof() {
      const d = record.draft, letter = d.letter.paragraphs.flat();
      const l = [...d.cv.summary, ...d.cv.roles.flatMap(r => r.lines), ...d.cv.projects, ...letter].find(x => x.id === picked);
      if (!l && picked && record.facts[picked]) {
        const off = (d.cv.hidden || []).includes(picked);
        return [el('h2', {textContent: 'Copied from your CV'}), el('p', {className: 'hint', textContent: 'The AI never changes this part.'}),
          el('button', {type: 'button', textContent: off ? 'Put back' : 'Leave out', on: () => change(off ? 'show' : 'hide', picked)})];
      }
      if (!l) {
        const removed = (d.removed || []).filter(r => r.area === shown);
        return [el('h2', {textContent: 'Proof'}), el('p', {className: 'muted', textContent: 'Select a line to see exactly where it comes from.'}),
          removed.length ? [el('h3', {textContent: 'Left out by the checker'}), ...removed.map(r => el('p', {style: 'font-size:13px'}, '“' + (r.rejected || r.text) + '”', el('span', {className: 'hint', style: 'display:block', textContent: r.note || ''})))] : null].flat();
      }
      const quotes = Object.fromEntries(d.requirements.map(q => [q.id, q])), ads = [...new Set([...l.sources, ...l.covers])].filter(i => quotes[i]);
      const own = l.sources.filter(i => record.facts[i]), edit = el('textarea', {value: l.text, 'aria-label': 'Edit this line'}), inLetter = letter.includes(l);
      return [el('h2', {textContent: {checked: 'Traced and checked', original: 'Your CV\'s own words', template: 'Word for word from your template', edited: 'Your own wording, not checked'}[l.state]}),
        own.length ? [el('h3', {textContent: own.some(i => i[0] === 'x') ? 'From your CV and letter template' : 'From your CV'}), ...own.map(i => el('blockquote', {textContent: record.facts[i]}))]
          : el('p', {className: 'hint', textContent: l.state === 'template' ? 'The AI never changes this part.' : 'This line makes no factual claim about you.'}),
        ads.length ? [el('h3', {textContent: 'What the ad asks'}), ...ads.map(i => el('blockquote', {className: 'ad', textContent: quotes[i].quote}))] : null,
        l.rejected && l.state !== 'edited' ? [el('h3', {textContent: 'First attempt, rejected'}), el('p', {style: 'font-size:13px;margin:0'}, '“' + l.rejected + '”', el('span', {className: 'hint', style: 'display:block', textContent: l.note}))] : null,
        el('h3', {textContent: 'Change it'}), edit,
        el('div', {className: 'row', style: 'margin-top:8px'}, el('button', {type: 'button', className: 'primary', textContent: 'Save', on: () => change('edit', l.id, edit.value)}),
          !!own.length && !inLetter && l.state !== 'original' && el('button', {type: 'button', textContent: 'Use CV wording', on: () => change('original', l.id)}),
          el('button', {type: 'button', className: 'ghost danger', textContent: 'Remove', on: () => { change('remove', l.id); }}))].flat();
    }
    function match(d) {
      return el('div', {className: 'card'}, el('div', {className: 'card-head'}, el('h2', {textContent: 'What the ad asks for'}),
          el('p', {className: 'hint', textContent: 'Gaps are never papered over: the CV and letter leave them out.'})),
        el('div', {className: 'needs'}, ...[...d.requirements].sort((a, b) => !!a.evidence.length - !!b.evidence.length).map(q => el('div', {className: 'need'},
          el('span', {className: q.evidence.length ? 'yes' : 'no', textContent: q.evidence.length ? '✓' : '–'}),
          el('div', {}, el('b', {textContent: q.text}), el('span', {className: 'muted', textContent: q.must ? '' : ' · nice to have'}),
            el('div', {className: 'hint', textContent: '“' + q.quote + '”'}),
            el('div', {style: 'font-size:13px'}, q.evidence.length ? q.evidence.map(i => record.facts[i]).slice(0, 3).join(' · ') : 'No clear evidence in your CV'))))));
    }
    async function change(action, line, text) {
      if (working) return;
      working = true;
      try {
        const next = await call('/' + record.id + '/line', {action, line, text: text || ''});
        if (action === 'remove') picked = null;
        say(''); render(next);
      } catch (e) { say(e.message); } finally { working = false; }
    }

    bar();
    refresh().catch(() => {});  // the job ad also needs to know what is already tailored
  })();
