const page = document.getElementById('page');
const dialog = document.getElementById('dialog');
let state, call, poll, pip;
let audio = null;

// Helpers. Text always goes in as text, never as HTML, because the research and
// the transcript come from other people.

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key in el && key !== 'list' && typeof value !== 'string') el[key] = value;
    else if (key === 'value') el.value = value;
    else el.setAttribute(key, value);
  }
  el.append(...children.flat(9).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

async function api(method, path, body) {
  const raw = body instanceof ArrayBuffer;
  const response = await fetch(`/api/${path}`, {
    method,
    headers: { 'Content-Type': raw ? 'application/octet-stream' : 'application/json' },
    body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
  });
  const kind = response.headers.get('Content-Type') || '';
  const data = kind.startsWith('application/json') ? await response.json() : await response.text();
  if (!response.ok) throw new Error(data.error || 'Something went wrong');
  return data;
}

let toastTimer;
function toast(message) {
  const el = document.getElementById('toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 5000);
}

// Runs an action and shows any error instead of failing silently.
const act = (fn) => async (event) => {
  event?.preventDefault?.();
  try { await fn(event); } catch (error) { toast(error.message); }
};

const field = (label, input, hint) => h('label', { class: 'field' }, h('span', {}, label), hint && h('small', {}, hint), input);
const area = (value, rows = 3, props = {}) => h('textarea', { rows, value: value || '', ...props });
const lines = (text) => text.split(',').map((x) => x.trim()).filter(Boolean);
const button = (label, onclick, kind = '') => h('button', { type: 'button', class: kind, onclick: act(onclick) }, label);
const dollars = (n) => `$${n < 0.1 ? n : n.toFixed(2)}`;

// Pages

const routes = { calls: callsPage, playbook: playbookPage, frameworks: frameworksPage, settings: settingsPage, call: callPage };

async function route() {
  clearInterval(poll);
  if (audio) stopAudio();
  pip?.close();
  call = null;
  const [name, id] = (location.hash.slice(1) || 'calls').split('/');
  try {
    state = await api('GET', 'state');
    for (const a of document.querySelectorAll('nav a')) {
      a.toggleAttribute('aria-current', a.hash === `#${name}` || (name === 'call' && a.hash === '#calls'));
    }
    await (routes[name] || callsPage)(id);
  } catch (error) {
    page.replaceChildren(h('p', { class: 'empty' }, error.message));
  }
}
window.addEventListener('hashchange', route);

function callsPage() {
  const { settings, ready, processors } = state;
  const inputs = {
    company: h('input', { required: true, placeholder: 'Fernhill Couriers' }),
    website: h('input', { placeholder: 'fernhill.example.com' }),
    contact: h('input', { placeholder: 'Sam Example' }),
    title: h('input', { placeholder: 'Head of Operations' }),
    goal: h('input', { placeholder: 'Agree a 30-day pilot' }),
    framework: h('select', {}, Object.values(state.frameworks).map((f) => h('option', { value: f.id }, f.name))),
  };
  inputs.framework.value = settings.framework;
  const price = processors[settings.processor];
  const note = !ready.research ? 'Research is off. Set PARALLEL_API_KEY to turn it on.'
    : settings.auto_research ? `Research starts when you add the call: ${settings.processor}, ${dollars(price.usd)} a run, ${price.time}.`
      : 'Automatic research is off in Settings. You can start it from the call.';
  const save = act(async () => {
    const made = await api('POST', 'calls', Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value])));
    location.hash = `call/${made.id}`;
  });
  page.replaceChildren(
    h('div', { class: 'columns' },
      h('section', {},
        h('h1', {}, 'Calls'),
        state.calls.length ? h('ul', { class: 'calls' }, state.calls.map((c) => h('li', {},
          h('a', { href: `#call/${c.id}` },
            h('strong', {}, c.company),
            h('span', { class: 'muted' }, [c.contact, c.title].filter(Boolean).join(', ') || 'No contact yet')),
          h('span', { class: 'muted' }, { none: '', starting: 'Researching', running: 'Researching', done: 'Researched', failed: 'Research failed' }[c.research]),
          h('span', { class: 'pill' }, c.turns ? `${c.framework} ${c.score}` : 'Not started'),
          button('Delete', async () => {
            if (!await confirmBox(`Delete the call with ${c.company}? The transcript and scores go too.`, 'Delete')) return;
            await api('DELETE', `calls/${c.id}`);
            route();
          }, 'quiet'))))
          : h('p', { class: 'empty' }, 'No calls yet. Fill in your playbook, then add your first call.')),
      h('form', { class: 'card', onsubmit: save },
        h('h2', {}, 'Add a call'),
        field('Company', inputs.company), field('Website', inputs.website),
        field('Contact', inputs.contact), field('Their title', inputs.title),
        field('What you want from the call', inputs.goal), field('Framework', inputs.framework),
        h('p', { class: 'muted' }, note),
        h('button', { class: 'primary' }, 'Add call'))));
}

function confirmBox(message, yes) {
  return new Promise((resolve) => {
    dialog.replaceChildren(h('p', {}, message), h('div', { class: 'row end' },
      button('Cancel', () => dialog.close('no')), button(yes, () => dialog.close('yes'), 'primary')));
    dialog.className = 'small';
    dialog.returnValue = 'no';
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), { once: true });
    dialog.showModal();
  });
}

// A list of small forms with add and remove. Used for objections, script and criteria.
function repeater(items, build, blank, addLabel) {
  const box = h('div', { class: 'repeat' });
  const readers = new Map();
  const add = (item) => {
    const { el, read } = build(item);
    const row = h('div', { class: 'item' }, el, button('Remove', () => { readers.delete(row); row.remove(); }, 'quiet'));
    readers.set(row, read);
    box.append(row);
  };
  items.forEach(add);
  return { el: h('div', {}, box, button(addLabel, () => add(blank))), read: () => [...box.children].map((row) => readers.get(row)()) };
}

function playbookPage() {
  const p = state.playbook;
  const keys = {
    company: h('input', { value: p.company }), offer: area(p.offer), icp: area(p.icp), voice: area(p.voice),
    proof: area(p.proof), private_notes: area(p.private_notes),
  };
  const objections = repeater(p.objections, (o) => {
    const name = h('input', { value: o.name }), triggers = h('input', { value: (o.triggers || []).join(', ') }), response = area(o.response, 2);
    return {
      el: [field('Objection', name), field('Phrases that signal it', triggers, 'Separate with commas'), field('Your answer', response)],
      read: () => ({ name: name.value.trim(), triggers: lines(triggers.value), response: response.value }),
    };
  }, { name: '' }, 'Add objection');
  const script = repeater(p.script, (s) => {
    const stage = h('input', { value: s.stage }), say = area(s.say, 2);
    return { el: [field('Step', stage), field('What you say', say)], read: () => ({ stage: stage.value.trim(), say: say.value }) };
  }, { stage: '' }, 'Add step');
  const save = () => api('PUT', 'playbook', {
    ...Object.fromEntries(Object.entries(keys).map(([k, el]) => [k, el.value])), objections: objections.read(), script: script.read(),
  });
  page.replaceChildren(h('form', { class: 'narrow', onsubmit: act(async () => { await save(); toast('Playbook saved'); }) },
    h('h1', {}, 'Playbook'),
    h('p', { class: 'muted' }, 'What the assistant knows about you. Suggested lines use only what you write here.'),
    field('Your company', keys.company),
    field('What you sell', keys.offer, 'Include prices and terms you are happy to say out loud'),
    field('Ideal customer', keys.icp, 'Who it fits, who buys, and who it does not fit'),
    field('Your voice', keys.voice, 'How you talk. Paste a few lines you have really said'),
    field('Proof you can quote', keys.proof, 'Results and facts that are true and cleared to share'),
    field('Private notes', keys.private_notes, 'Shown only to you on the call. Never sent to the AI or to research'),
    h('h2', {}, 'Common objections'), objections.el,
    h('h2', {}, 'Call script'), h('p', { class: 'muted' }, 'New calls start with these steps as checkboxes.'), script.el,
    h('div', { class: 'row sticky' }, h('button', { class: 'primary' }, 'Save playbook'))));
}

function frameworkForm(framework) {
  const name = h('input', { value: framework.name });
  const criteria = repeater(framework.criteria, (c) => {
    const inputs = {
      name: h('input', { value: c.name }), weight: h('input', { type: 'number', min: '0', max: '10', step: '1', value: String(c.weight) }),
      good: area(c.good, 2), ask: area(c.ask, 2), signals: h('input', { value: (c.signals || []).join(', ') }),
    };
    return {
      el: [h('div', { class: 'row' }, field('Criterion', inputs.name), field('Weight', inputs.weight)),
        field('What covered looks like', inputs.good), field('Question to ask', inputs.ask),
        field('Phrases that signal it', inputs.signals, 'Used when no AI is connected')],
      read: () => ({ id: c.id, name: inputs.name.value, weight: Number(inputs.weight.value), good: inputs.good.value, ask: inputs.ask.value, signals: lines(inputs.signals.value) }),
    };
  }, { name: '', weight: 1 }, 'Add criterion');
  return { el: [field('Name', name), criteria.el], read: () => ({ id: framework.id, name: name.value, criteria: criteria.read() }) };
}

function frameworksPage(id) {
  const all = Object.values(state.frameworks);
  const current = id === 'new' ? { name: '', criteria: [] } : state.frameworks[id] || state.frameworks[state.settings.framework] || all[0];
  const form = frameworkForm(current);
  page.replaceChildren(h('form', { class: 'narrow', onsubmit: act(async () => {
    const saved = await api('PUT', 'frameworks', form.read());
    toast(`${saved.name} saved. New calls will use this version.`);
    state = await api('GET', 'state');
    if (id !== saved.id) location.hash = `frameworks/${saved.id}`;
  }) },
  h('h1', {}, 'Frameworks'),
  h('div', { class: 'tabs' }, all.map((f) => h('a', { href: `#frameworks/${f.id}`, 'aria-current': f === current ? 'true' : null }, f.name)),
    h('a', { href: '#frameworks/new', 'aria-current': id === 'new' ? 'true' : null }, 'New')),
  h('p', { class: 'muted' }, 'Change the criteria and weights to fit how you sell. A weight of 0 tracks something without scoring it.'),
  form.el, h('div', { class: 'row sticky' }, h('button', { class: 'primary' }, 'Save framework'))));
}

function settingsPage() {
  const { settings: s, ready, processors } = state;
  const select = (value, options) => {
    const el = h('select', {}, options.map(([v, label]) => h('option', { value: v }, label)));
    el.value = value;
    return el;
  };
  const inputs = {
    provider: select(s.provider, [['rules', 'No AI: phrase matching'], ['claude', 'Claude Code'], ['openai', 'Ollama or another compatible server']]),
    live_model: h('input', { value: s.live_model }), review_model: h('input', { value: s.review_model }),
    openai_url: h('input', { value: s.openai_url }), openai_model: h('input', { value: s.openai_model, placeholder: 'The name of a model you have pulled' }),
    framework: select(s.framework, Object.values(state.frameworks).map((f) => [f.id, f.name])),
    processor: select(s.processor, Object.entries(processors).map(([k, p]) => [k, `${k}: ${dollars(p.usd)} a run, ${p.time}`])),
  };
  const auto = h('input', { type: 'checkbox', checked: s.auto_research });
  const claude = h('div', {}, field('Model during the call', inputs.live_model, 'A small, fast model keeps up best'), field('Model for the review', inputs.review_model),
    !ready.claude && h('p', { class: 'warn' }, 'Claude Code was not found on this computer.'));
  const server = h('div', {}, field('Server address', inputs.openai_url), field('Model name', inputs.openai_model));
  const show = () => { claude.hidden = inputs.provider.value !== 'claude'; server.hidden = inputs.provider.value !== 'openai'; };
  inputs.provider.addEventListener('change', show);
  show();
  page.replaceChildren(h('form', { class: 'narrow', onsubmit: act(async () => {
    await api('PUT', 'settings', { ...Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value])), auto_research: auto.checked });
    toast('Settings saved');
    route();
  }) },
  h('h1', {}, 'Settings'),
  h('h2', {}, 'Who reads the call'), field('Assistant', inputs.provider), claude, server,
  h('h2', {}, 'Research before the call'),
  field('Parallel processor', inputs.processor, 'ultra8x is the deepest. Lower tiers are faster and cheaper'),
  h('label', { class: 'check' }, auto, 'Start research as soon as I add a call'),
  h('p', { class: ready.research ? 'muted' : 'warn' }, ready.research ? 'PARALLEL_API_KEY is set.' : 'Set PARALLEL_API_KEY before starting the app to turn research on.'),
  h('h2', {}, 'Scoring'), field('Default framework', inputs.framework),
  h('h2', {}, 'Listening'), h('p', { class: 'muted' }, ready.audio ? 'Speech to text is installed and runs on this computer.' : 'Speech to text is not installed. Run: pip install -r requirements-audio.txt'),
  h('div', { class: 'row sticky' }, h('button', { class: 'primary' }, 'Save settings'))));
}

// The call page. The transcript box and the notes keep their place while the rest redraws.

let parts, tab, lastSeen;

async function callPage(id) {
  call = await api('GET', `calls/${id}`);
  tab = call.turns.length ? 'live' : 'research';
  lastSeen = '';
  parts = Object.fromEntries(['head', 'tabs', 'list', 'steps', 'coach', 'turns', 'research', 'review'].map((k) => [k, h('div', { class: k === 'tabs' ? 'views' : k })]));
  parts.live = h('div', { class: 'live' },
    h('section', { class: 'card checklist' }, parts.list, parts.steps),
    h('section', { class: 'card talk' }, listenBar(), parts.turns, composer()),
    h('section', { class: 'side' }, parts.coach));
  page.replaceChildren(parts.head, parts.tabs, parts.live, parts.research, parts.review);
  draw();
  poll = setInterval(async () => {
    try { update(await api('GET', `calls/${id}`)); } catch { /* the server is restarting: try again next time */ }
  }, 1500);
}

function update(next) {
  if (!call || next.id !== call.id || next.version < call.version) return;
  call = next;
  draw();
}

const post = async (action, body, method = 'POST') => update(await api(method, `calls/${call.id}/${action}`, body));

function draw() {
  const seen = `${call.version}|${call.thinking}|${tab}`;
  if (seen === lastSeen) return;
  lastSeen = seen;
  const s = call.score;
  parts.head.replaceChildren(
    h('div', {}, h('h1', {}, call.company), h('p', { class: 'muted' }, [call.contact, call.title].filter(Boolean).join(', '), call.goal && ` · Goal: ${call.goal}`)),
    h('div', { class: 'score' }, h('strong', {}, String(s.total)), h('span', {}, `${call.framework.name} score`, h('br'), `${s.covered} of ${s.count} covered`)));
  const names = { research: 'Before', live: 'During', review: 'After' };
  parts.tabs.replaceChildren(h('div', { class: 'tabs' }, Object.entries(names).map(([k, label]) =>
    h('button', { type: 'button', 'aria-current': tab === k ? 'true' : null, onclick: () => { tab = k; draw(); } }, label))));
  parts.live.hidden = tab !== 'live';
  parts.research.hidden = tab !== 'research';
  parts.review.hidden = tab !== 'review';
  drawList();
  drawCoach();
  drawTurns();
  drawResearch();
  drawReview();
}

function drawList() {
  const { rows, gaps } = call.score;
  // Keep keyboard focus on the same control after a redraw.
  const focused = document.activeElement?.dataset?.key;
  parts.list.replaceChildren(
    h('div', { class: 'row spread' }, h('h2', {}, call.framework.name), button('Adjust', adjust, 'quiet')),
    h('ul', { class: 'checks' }, rows.map((r) => {
      const covered = r.score >= 2;
      const tick = h('input', { type: 'checkbox', checked: covered, 'data-key': `t-${r.id}`,
        onchange: act((e) => post('check', { criterion: r.id, score: e.target.checked ? 3 : 0 })) });
      const level = h('select', { 'aria-label': `${r.name} score`, 'data-key': `s-${r.id}`, onchange: act((e) => post('check', { criterion: r.id, score: Number(e.target.value) })) },
        [0, 1, 2, 3].map((n) => h('option', { value: String(n) }, `${n}/3`)));
      level.value = String(r.score);
      return h('li', { class: `level-${r.score}${gaps[0] === r.id ? ' next' : ''}` },
        h('div', { class: 'row spread' }, h('label', { class: 'check' }, tick, h('strong', {}, r.name)), level),
        r.evidence && h('q', {}, r.evidence),
        !covered && h('p', { class: 'muted' }, r.gap || r.good),
        r.by === 'you' && h('p', { class: 'lock' }, 'Set by you. ', h('button', { type: 'button', class: 'link', onclick: act(() => post('check', { criterion: r.id, score: null })) }, 'Let the assistant update it')));
    })));
  parts.steps.replaceChildren(...(call.steps.length ? [
    h('h2', {}, `Script (${call.score.steps_done} of ${call.score.steps_count})`),
    h('ul', { class: 'checks' }, call.steps.map((step) => h('li', {},
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: step.done, 'data-key': `p-${step.id}`, onchange: act((e) => post('step', { step: step.id, done: e.target.checked })) }), h('span', {}, step.stage)),
      !step.done && h('p', { class: 'muted' }, step.say)))),
  ] : []));
  if (focused) page.querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus();
}

function drawCoach() {
  const c = call.coach, s = call.score;
  const first = call.framework.criteria.find((x) => x.id === s.gaps[0]);
  const ask = c.ask || first?.ask;
  const flag = c.check_numbers?.length > 0 && h('p', { class: 'warn' }, `Check before you say it: ${c.check_numbers.join(', ')} is not in your playbook.`);
  parts.coach.replaceChildren(...[
    c.objection && h('div', { class: 'card hot' }, h('h2', {}, `Objection: ${c.objection.name}`), h('p', { class: 'say' }, c.objection.response)),
    c.say && h('div', { class: 'card' }, h('h2', {}, 'Say'), h('p', { class: 'say' }, c.say), flag),
    ask && h('div', { class: 'card' }, h('h2', {}, 'Ask next'), h('p', { class: 'say' }, ask)),
    !ask && h('div', { class: 'card' }, h('p', {}, 'Everything is covered. Agree the next step.')),
    h('p', { class: 'muted' }, call.thinking ? 'Reading the last few lines…' : s.talk_share === null ? 'Nothing said yet.' : `You've talked ${s.talk_share}% of the time and asked ${s.questions} questions.`),
    c.warning && h('p', { class: 'warn' }, c.warning),
    state.playbook.private_notes && h('details', { class: 'card' }, h('summary', {}, 'Private notes'), h('p', {}, state.playbook.private_notes)),
  ].filter(Boolean));
}

function drawTurns() {
  const box = parts.turns;
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  box.replaceChildren(...(call.turns.length ? call.turns.map((t) => h('p', { class: `turn ${t.speaker}` }, h('b', {}, t.speaker === 'rep' ? 'Me' : 'Them'), t.text))
    : [h('p', { class: 'empty' }, 'The transcript shows up here. Listen to the call, type lines as you go, or paste a transcript.')]));
  if (atEnd) box.scrollTop = box.scrollHeight;
}

function composer() {
  const text = area('', 2, { placeholder: 'Type what was said, or paste lines that start with Me: or Them:', 'aria-label': 'What was said' });
  const send = (speaker) => async () => {
    const value = text.value.trim();
    if (!value) return;
    const pasted = /^(me|rep|seller|them|prospect|buyer)\s*:/i.test(value);
    await post('turns', pasted ? { transcript: value } : { speaker, text: value });
    text.value = '';
    text.focus();
  };
  text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); act(send('prospect'))(); } });
  return h('div', { class: 'composer' }, text, h('div', { class: 'row' }, button('They said', send('prospect'), 'primary'), button('I said', send('rep')), h('small', { class: 'muted' }, 'Enter adds a line from them')));
}

function adjust() {
  const picker = h('select', {}, h('option', { value: '' }, `Keep ${call.framework.name}`), Object.values(state.frameworks).map((f) => h('option', { value: f.id }, f.name)));
  let form = frameworkForm(call.framework);
  const body = h('div', {}, form.el);
  picker.addEventListener('change', () => { form = frameworkForm(state.frameworks[picker.value] || call.framework); body.replaceChildren(...[form.el].flat()); });
  dialog.className = 'large';
  dialog.replaceChildren(h('h2', {}, 'Adjust the checklist'),
    h('p', { class: 'muted' }, 'Changes apply to this call only. Scores stay with any criterion you keep.'),
    field('Switch framework', picker), body,
    h('div', { class: 'row end sticky' }, button('Cancel', () => dialog.close()),
      button('Apply', async () => { await post('framework', form.read(), 'PUT'); dialog.close(); }, 'primary')));
  dialog.showModal();
}

// Listening. Your microphone and the call's tab are separate streams, so the
// assistant always knows who spoke.

function listenBar() {
  const consent = h('input', { type: 'checkbox' });
  const status = h('small', { class: 'muted' });
  const toggle = button('Start listening', async () => {
    if (audio) return stopAudio();
    if (!state.ready.audio) throw new Error('Install speech to text first: pip install -r requirements-audio.txt');
    if (!consent.checked) throw new Error('Tell everyone on the call first, then tick the box');
    await startAudio();
    toggle.textContent = 'Stop listening';
    status.textContent = 'Listening. Audio stays on this computer.';
    audio.onstop = () => { toggle.textContent = 'Start listening'; status.textContent = ''; };
  });
  return h('div', { class: 'listen' }, h('div', { class: 'row' }, toggle, 'documentPictureInPicture' in window && button('Pop out', popOut)),
    h('label', { class: 'check' }, consent, h('small', {}, 'Everyone on the call knows it is being transcribed')), status);
}

async function startAudio() {
  const id = call.id;
  const streams = [];
  try {
    // The tab picker has to come first: browsers only allow it right after a click.
    const theirs = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: { suppressLocalAudioPlayback: false }, systemAudio: 'include' });
    streams.push(theirs);
    if (!theirs.getAudioTracks().length) throw new Error('No sound was shared. Pick the call\'s tab and turn on "Also share tab audio"');
    const mine = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    streams.push(mine);
    const context = new AudioContext({ sampleRate: 16000 });
    await context.audioWorklet.addModule('/audio.js');
    let queue = Promise.resolve();
    const nodes = [[theirs, 'prospect'], [mine, 'rep']].map(([stream, speaker]) => {
      const node = new AudioWorkletNode(context, 'clipper');
      node.port.onmessage = ({ data }) => {
        queue = queue.then(async () => update(await api('POST', `calls/${id}/audio?speaker=${speaker}`, data))).catch((e) => toast(e.message));
      };
      context.createMediaStreamSource(new MediaStream(stream.getAudioTracks())).connect(node).connect(context.destination);
      return node;
    });
    audio = { streams, context, nodes };
    theirs.getAudioTracks()[0].addEventListener('ended', () => audio && stopAudio());
  } catch (error) {
    streams.forEach((s) => s.getTracks().forEach((t) => t.stop()));
    throw error.name === 'NotAllowedError' ? new Error('Listening needs permission for the call\'s tab and your microphone') : error;
  }
}

function stopAudio() {
  const { streams, context, nodes, onstop } = audio;
  audio = null;
  nodes.forEach((n) => n.port.postMessage('finish'));
  streams.forEach((s) => s.getTracks().forEach((t) => t.stop()));
  setTimeout(() => context.close(), 500);
  onstop?.();
}

// A small window that stays on top of your call app.
async function popOut() {
  pip = await documentPictureInPicture.requestWindow({ width: 380, height: 560 });
  pip.document.head.append(h('link', { rel: 'stylesheet', href: '/style.css' }));
  pip.document.body.className = 'pip';
  const home = parts.live, side = parts.coach.parentElement, list = parts.list.parentElement;
  pip.document.body.append(side, list);
  pip.addEventListener('pagehide', () => { home.prepend(list); home.append(side); pip = null; });
}

// Before

function safeLink(url, label) {
  return /^https?:\/\//i.test(url || '') ? h('a', { href: url, target: '_blank', rel: 'noreferrer noopener' }, label || url) : h('span', {}, label || url || '');
}

function drawResearch() {
  const r = call.research, box = parts.research;
  const { ready, settings, processors } = state;
  const price = processors[settings.processor];
  const start = (label) => ready.research
    ? h('div', {}, button(label, () => post('research', {}), 'primary'), h('p', { class: 'muted' }, `${settings.processor}: ${dollars(price.usd)} a run, takes ${price.time}.`))
    : h('p', { class: 'warn' }, 'Set PARALLEL_API_KEY before starting the app to turn research on.');
  if (r.status === 'none') return box.replaceChildren(h('div', { class: 'card' }, h('h2', {}, 'Research'), h('p', {}, 'Find out who they are before you speak: recent news, likely problems, and a question for each part of your checklist.'), start('Start research')));
  if (r.status === 'failed') return box.replaceChildren(h('div', { class: 'card' }, h('h2', {}, 'Research failed'), h('p', { class: 'warn' }, r.error), start('Try again')));
  if (r.status !== 'done') return box.replaceChildren(h('div', { class: 'card' }, h('h2', {}, 'Researching'), h('p', {}, `This takes ${processors[r.processor]?.time || 'a while'}. You can close this page. If you close the app, it picks up again when you reopen it.`)));

  const d = r.result;
  const names = Object.fromEntries(call.framework.criteria.map((c) => [c.id, c.name]));
  const list = (title, items) => items?.length > 0 && h('div', {}, h('h3', {}, title), h('ul', {}, items.map((x) => h('li', {}, x))));
  const text = (title, value) => value && h('div', {}, h('h3', {}, title), h('p', {}, value));
  const seen = new Set();
  const sources = (r.basis || []).flatMap((b) => b.citations || []).filter((c) => c.url && !seen.has(c.url) && seen.add(c.url));
  const weak = [...new Set((r.basis || []).filter((b) => b.confidence === 'low').map((b) => String(b.field).split('.')[0].replaceAll('_', ' ')))];
  box.replaceChildren(h('div', { class: 'brief' },
    h('section', { class: 'card' }, h('h2', {}, 'Open with'), h('p', { class: 'say' }, d.opener), text('Company', d.summary), text('Fit', d.icp_fit), text('Contact', d.contact),
      list('Recent events', d.recent_events), list('Likely problems', d.likely_pains), list('Tools they use', d.current_tools), list('Objections to expect', d.likely_objections)),
    h('section', { class: 'card' }, h('h2', {}, `${call.framework.name}: what to find out`),
      h('p', { class: 'muted' }, 'These are guesses from public sources. They score nothing until the prospect says them.'),
      (d.criteria || []).filter((c) => names[c.id]).map((c) => h('div', {}, h('h3', {}, names[c.id]), h('p', { class: 'muted' }, c.known), h('p', {}, c.ask))),
      weak.length > 0 && h('p', { class: 'warn' }, `Low confidence, so check first: ${weak.join(', ')}.`),
      sources.length > 0 && h('details', {}, h('summary', {}, `Sources (${sources.length})`), h('ul', {}, sources.map((s) => h('li', {}, safeLink(s.url, s.title))))),
      ready.research && h('details', {}, h('summary', {}, 'Run it again'), start('Start a new run')))));
}

// After

function drawReview() {
  const r = call.review, s = call.score;
  const byId = Object.fromEntries(s.rows.map((x) => [x.id, x]));
  const list = (title, items) => items?.length > 0 && h('div', {}, h('h3', {}, title), h('ul', {}, items.map((x) => h('li', {}, x))));
  parts.review.replaceChildren(h('div', { class: 'brief' },
    h('section', { class: 'card' }, h('h2', {}, `${s.total} out of 100`),
      h('ul', {}, h('li', {}, `${s.covered} of ${s.count} criteria covered`),
        s.talk_share !== null && h('li', {}, `You talked ${s.talk_share}% of the time`),
        h('li', {}, `You asked ${s.questions} questions`),
        s.steps_count > 0 && h('li', {}, `${s.steps_done} of ${s.steps_count} script steps done`)),
      s.gaps.length > 0 && h('div', {}, h('h3', {}, 'Still open, biggest first'), h('ul', {}, s.gaps.map((id) => h('li', {}, h('strong', {}, byId[id].name), ' ', byId[id].ask || byId[id].good)))),
      h('div', { class: 'row' }, button('Write the review', async (e) => {
        const b = e.target;
        b.disabled = true;
        b.textContent = 'Writing…';
        try { await post('review', {}); } finally { b.disabled = false; b.textContent = 'Write the review'; }
      }, 'primary'),
      button('Download notes', async () => {
        const url = URL.createObjectURL(new Blob([await api('GET', `calls/${call.id}/export`)], { type: 'text/markdown' }));
        h('a', { href: url, download: `${call.id}.md` }).click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }))),
    r && h('section', { class: 'card' }, h('h2', {}, 'Review'), r.warning && h('p', { class: 'warn' }, r.warning), r.summary && h('p', {}, r.summary),
      list('Went well', r.went_well), list('Do differently', r.improve), list('Next steps', r.next_steps),
      r.follow_up_email && h('div', {}, h('h3', {}, 'Follow-up email'), h('p', { class: 'email' }, r.follow_up_email),
        r.check_numbers?.length > 0 && h('p', { class: 'warn' }, `Check before you send it: ${r.check_numbers.join(', ')} was not in the call or your playbook.`),
        button('Copy email', async () => { await navigator.clipboard.writeText(r.follow_up_email); toast('Copied'); })))));
}

route();
