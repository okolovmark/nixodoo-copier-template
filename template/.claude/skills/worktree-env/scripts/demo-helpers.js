// The `demo` object a scenario gets from `wt-browser.sh <slug> record`: the recording in the
// demo format, its cards (title, program, summary), the step chip, captions, callouts, the
// checks of what the user sees, the recipient's mailbox, and the voice. One async function
// expression: record calls it with the session's page and its env (key, url, title, program,
// cast, frame, panes, not-covered lines, blur list, mail, voice, state) and passes the result on.
//
// A demo is a recorded scenario test on a fictional cast: the program lists the task's UI test
// cases as steps, each with its expected result, and every step checks that result on screen
// or in the mailbox. A check that fails stops the take (record keeps it as
// <KEY>_demo.failed.mp4). Each pane is a browser context of its own, logged in here as its cast
// member before the take; demo.start() refuses a pane that is logged in as anyone else.
//
// Panes (wt-demo.py lays them out): one user at 1280x720; two panes side by side, 960x1080
// each, in a 1920x1080 frame (two users, or a user and the live mailbox); the 2x2 grid, each
// pane at 1280x720 shown at 960x540 (three users, or two and the mailbox, the step list
// filling a free quadrant). A card or a caption spans the whole frame, drawn on each pane with
// its share of it.
//
// The voice (every take) speaks where the screen moves: the title, the why, each step's caption
// as its action runs, the result line and one sentence on what is not covered. The rest of a
// card stays on screen, silent, a second per item: a viewer who wants the detail pauses. Every
// line it reads is made first, the wait cut out of the video afterwards, then the clip laid
// under the moment the line shows.
async (page, env) => {
  // Single quotes only: it goes inside style="...".
  const sans = "font-family: system-ui, -apple-system, 'Segoe UI', sans-serif";
  const green = '#2a9d55';
  const red = '#e63946';
  const accent = '#3a6ff7';
  const amber = '#f4a259';
  const escape = text => String(text).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
  const squash = text => String(text ?? '').replace(/\s+/g, ' ').trim();
  const shorten = (text, max = 70) => (text.length > max ? text.slice(0, max - 1) + '…' : text);
  const pulseStyle = `<style>@keyframes wt-demo-pulse { 0%, 100% { box-shadow: 0 0 0 0 rgba(58, 111, 247, 0); }
    50% { box-shadow: 0 0 0 6px rgba(58, 111, 247, .6); } }</style>`;
  const pulsing = 'animation: wt-demo-pulse 1.1s ease-in-out infinite;';
  // How far into its spoken caption a step's action starts.
  const leadMs = 1000;

  const frame = env.frame;
  // Card text grows with the frame: px at 1280x720, half as much again at 1920x1080.
  const px = n => `${Math.round(n * frame.height / 720)}px`;
  const browser = page.context().browser();
  if (!browser)
    throw new Error('the session browser cannot open a context per pane: record needs a browser of its own');
  const allowed = env.allowedOrigins.map(o => new RegExp('^' + o.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]*') + '(/|$)'));
  const hold = ms => page.waitForTimeout(ms);
  const castOf = role => env.cast.find(m => m.role === role);

  // The blur: contact and identity fields, by name, in form widgets and list cells, on every
  // document a user pane loads. demo.unblur adds a rule that lifts it for one field.
  const blurRule = names => names.map(n => `.o_field_widget[name="${n}"], td.o_data_cell[name="${n}"]`).join(',\n');
  const styleScript = (id, css) => `(() => {
    const put = () => {
      if (document.getElementById(${JSON.stringify(id)})) return;
      const style = document.createElement('style');
      style.id = ${JSON.stringify(id)};
      style.textContent = ${JSON.stringify(css)};
      (document.head || document.documentElement).appendChild(style);
    };
    if (document.documentElement) put();
    else new MutationObserver((_, o) => { if (document.documentElement) { put(); o.disconnect(); } })
      .observe(document, { childList: true });
  })();`;
  const blurCss = env.blur.length ? `${blurRule(env.blur)} { filter: blur(6px); }` : '';

  // The mailbox pane: the session's Mailpit, the cast's mail only (their reserved domain; the
  // session's tag where Mailpit takes it).
  const mailTerms = env.mail ? [env.mail.tag ? `tag:"${env.mail.tag}"` : '', `to:"${env.castDomain}"`].filter(Boolean).join(' ') : '';
  const mailboxUrl = env.mail ? `${env.mail.url}/search?q=${encodeURIComponent(mailTerms)}` : '';

  const state = env.state && JSON.stringify(env.state.program) === JSON.stringify(env.program)
    ? { ...env.state, voice: { cuts: [], clips: [] } }
    : { program: env.program, results: [], voice: { cuts: [], clips: [] } };
  let recording = false;
  let t0 = 0;               // when the recording started: the voice's times count from it
  let current = 0;          // the program step under way, 1-based; 0 before the first
  let startedAt = Date.now();  // mail older than the take does not count
  let chip = null;
  let paneMarks = null;
  let mailCount = -1;

  // Every overlay the take shows, so that stop() removes what is left: the page keeps an
  // overlay across navigations, into the next take and the next screenshot.
  const live = new Set();
  const overlay = async (target, html, options) => {
    const shown = await target.screencast.showOverlay(html, options);
    const handle = { dispose: async () => { if (live.delete(handle)) await shown.dispose().catch(() => {}); } };
    live.add(handle);
    if (options?.duration)
      setTimeout(() => live.delete(handle), options.duration);
    return handle;
  };

  // One context per pane, at the size it is recorded at, held to the env's own origins. A pane
  // that cannot be set up closes them all: record calls stop() only on a demo it got.
  const contexts = [];
  const panes = [];
  let userPanes = [];
  let mailboxPane = null;
  let stepsPane = null;
  try {
    for (const spec of env.panes) {
      const context = await browser.newContext({ viewport: { width: spec.width, height: spec.height } });
      contexts.push(context);
      await context.route('**/*', route =>
        allowed.some(a => a.test(route.request().url())) ? route.continue() : route.abort('blockedbyclient'));
      if (spec.kind === 'user' && blurCss)
        await context.addInitScript({ content: styleScript('wt-demo-blur', blurCss) });
      panes.push({ ...spec, page: await context.newPage() });
    }
    userPanes = panes.filter(p => p.kind === 'user');
    mailboxPane = panes.find(p => p.kind === 'mailbox');
    stepsPane = panes.find(p => p.kind === 'steps');

    // Each user pane logs in as its cast member, off camera.
    for (const pane of userPanes) {
      const member = castOf(pane.role);
      await pane.page.goto(env.url + '/web/login');
      const answer = await pane.page.evaluate(async ({ db, login, password }) => {
        const response = await fetch('/web/session/authenticate', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { db, login, password } }),
        });
        return response.json();
      }, { db: env.db, login: member.login, password: member.password });
      if (!answer.result?.uid)
        throw new Error(`the cast member ${member.role} (${member.login}) could not log in: ${JSON.stringify(answer.error || answer)}`);
      await pane.page.goto(env.url + '/web');
      await pane.page.locator('.o_main_navbar').first().waitFor({ timeout: 60000 });
    }
    if (mailboxPane)
      await mailboxPane.page.goto(mailboxUrl);
  } catch (error) {
    await Promise.all(contexts.map(c => c.close().catch(() => {})));
    throw error;
  }

  // An overlay on every pane, each showing its share of a frame-wide layer: the layer moved by
  // the pane's place in the frame and grown back by its scale.
  const showFrame = async (html, options) => {
    const shown = await Promise.all(panes.map(p => overlay(p.page, `
      <div style="position: absolute; left: 0; top: 0; width: ${frame.width}px; height: ${frame.height}px;
        transform-origin: 0 0; transform: scale(${1 / p.scale}) translate(${-p.x}px, ${-p.y}px);
        pointer-events: none;">${html}</div>`, options)));
    return { dispose: async () => { await Promise.all(shown.map(s => s.dispose())); } };
  };
  const card = inner => `${pulseStyle}
    <div style="position: absolute; inset: 0; background: #10141c; color: #fff; ${sans};
      display: flex; align-items: center; justify-content: center;">
      <div style="max-width: ${Math.round(frame.width * 0.76)}px;">${inner}</div></div>`;
  const plate = (ok, label, expected, actual) => `
    <div style="padding: 10px 18px; background: ${ok ? green : red}; color: #fff; border-radius: 8px;
      ${sans}; font-size: 17px; font-weight: 600; box-shadow: 0 4px 12px rgba(0, 0, 0, .3);
      max-width: 820px;">
      ${label ? `<div style="font-size: 14px; opacity: .85; margin-bottom: 2px;">${escape(label)}</div>` : ''}
      Expected: ${escape(shorten(expected))} &nbsp;·&nbsp; ${ok ? 'On screen' : 'Found'}: ${escape(shorten(actual))}
      &nbsp;${ok ? '✓' : '✗'}</div>`;
  const stepOf = n => state.program.steps[n - 1];

  // The voice. synth makes the clips of the lines given, one wait the video loses afterwards;
  // play lays a clip under this moment and answers how long it lasts.
  const synth = async texts => {
    if (!env.voice)
      return texts.map(() => null);
    const began = Date.now();
    const clips = [];
    for (const text of texts) {
      const response = await fetch(`${env.voice.url}/say`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) });
      const body = await response.json();
      if (!response.ok)
        throw new Error(`the voice could not read "${text}": ${body.error}`);
      clips.push({ file: body.file, ms: Math.round(body.duration * 1000) });
    }
    if (recording)
      state.voice.cuts.push([began - t0, Date.now() - t0]);
    return clips;
  };
  const play = clip => {
    if (!clip)
      return 0;
    if (recording)
      state.voice.clips.push({ file: clip.file, at: Date.now() - t0 });
    return clip.ms;
  };

  // A card whose lines the voice reads one by one, the line read pulsing and the other read lines
  // dimmed; then the card whole, silent, a second per item on it (a step, a group of cases), at
  // least two. Without the voice, or with nothing to read or count, it shows whole for ms.
  const readCard = async (render, lines, items, ms) => {
    const clips = await synth(lines.map(l => l.say));
    let shown = null;
    const swap = async html => {
      const next = await showFrame(card(html));
      if (shown)
        await shown.dispose();
      shown = next;
    };
    if (!env.voice || (!lines.length && !items)) {
      await swap(render(-1));
      await hold(ms);
      await shown.dispose();
      return;
    }
    for (let i = 0; i < lines.length; i++) {
      await swap(render(i));
      await hold(play(clips[i]) + 350);
    }
    await swap(render(-1));
    await hold(Math.max(2000, 1000 * items));
    await shown.dispose();
  };
  const line = (reading, i, html, style = '') => {
    const look = reading < 0 ? '' : (i === reading
      ? `background: rgba(58, 111, 247, .22); border-radius: 8px; ${pulsing}` : 'opacity: .35;');
    return `<div style="padding: 4px 10px; margin: 2px -10px; ${style} ${look}">${html}</div>`;
  };

  // The step list, in the grid's free quadrant: the program with the step under way marked.
  const renderSteps = async () => {
    if (!stepsPane)
      return;
    const items = state.program.steps.map((s, i) => {
      const n = i + 1;
      const done = state.results[i]?.checks?.length;
      const mark = n === current ? '▶' : (done ? '✓' : `${n}.`);
      return `<li style="margin: 14px 0; padding: 8px 14px; border-radius: 8px; ${n === current
        ? `background: ${accent};` : (done ? 'opacity: .7;' : 'opacity: .45;')}">
        <b>${mark} ${escape(s.title)}</b>${s.role ? ` <span style="opacity: .75;">(${escape(s.role)})</span>` : ''}
        <div style="font-size: 20px; opacity: .85;">Expected: ${escape(s.expected)}</div></li>`;
    }).join('');
    await stepsPane.page.setContent(`<html><body style="margin: 0; background: #10141c; color: #fff; ${sans};">
      <div style="padding: 40px 56px;"><div style="font-size: 22px; letter-spacing: .08em;
        text-transform: uppercase; opacity: .6;">Steps</div>
      <ol style="list-style: none; padding: 0; font-size: 26px;">${items}</ol></div></body></html>`);
  };

  // The mailbox pane again when the cast's mail changed: no reload while nothing came.
  const searchMail = async terms => {
    const response = await fetch(`${env.mail.api}/api/v1/search?query=${encodeURIComponent(terms)}`);
    if (!response.ok)
      throw new Error(`Mailpit answered ${response.status}`);
    return (await response.json()).messages || [];
  };
  const refreshMailbox = async () => {
    if (!mailboxPane)
      return;
    const count = (await searchMail(mailTerms)).length;
    if (count !== mailCount) {
      mailCount = count;
      await mailboxPane.page.goto(mailboxUrl);
    }
  };

  // Pane labels in a take of two or more panes: role and name over each, the acting one framed.
  const markPanes = async () => {
    if (panes.length < 2)
      return;
    if (paneMarks)
      await paneMarks.dispose();
    const acting = current && stepOf(current)?.role;
    const shown = await Promise.all(panes.filter(p => p.kind !== 'steps').map(p => {
      const who = p.kind === 'user' ? castOf(p.role) : null;
      const active = acting && p.role === acting;
      const grow = 1 / p.scale;
      return overlay(p.page, `
        ${active ? `<div style="position: absolute; inset: 0; border: ${Math.round(5 * grow)}px solid ${accent};"></div>`
          : (acting ? '<div style="position: absolute; inset: 0; background: rgba(16, 20, 28, .38);"></div>' : '')}
        <div style="position: absolute; top: ${Math.round(10 * grow)}px; left: 50%; transform: translateX(-50%);
          padding: 6px 16px; border-radius: 6px; ${sans}; font-size: ${Math.round(16 * grow)}px; font-weight: 600;
          background: ${active ? accent : 'rgba(16, 20, 28, .8)'}; color: #fff; white-space: nowrap;">
          ${p.kind === 'mailbox' ? 'Mailbox' : `${escape(p.role)}${who?.name ? ' · ' + escape(who.name) : ''}`}</div>`);
    }));
    paneMarks = { dispose: async () => { await Promise.all(shown.map(s => s.dispose())); } };
  };

  const record = async (ok, label, expected, actual, where, ms) => {
    if (!current)
      throw new Error('a check before demo.begin(1): every check belongs to a program step');
    state.results[current - 1] = state.results[current - 1] || { checks: [] };
    state.results[current - 1].checks.push({ label, expected, actual, ok });
    const target = where?.page || panes[0].page;
    // No wait for an element that is not there: { count: 0 } passes on it.
    const box = where?.locator ? await where.locator.first().boundingBox({ timeout: 1000 }).catch(() => null) : null;
    const below = box && box.y + box.height + 90 < (target.viewportSize()?.height || frame.height);
    const shown = await overlay(target, `
      ${box ? `<div style="position: absolute; top: ${box.y - 5}px; left: ${box.x - 5}px;
        width: ${box.width + 10}px; height: ${box.height + 10}px; outline: 4px solid ${ok ? green : red};
        border-radius: 6px;"></div>` : ''}
      <div style="position: absolute; ${box
        ? (below ? `top: ${box.y + box.height + 16}px;` : `top: ${Math.max(box.y - 70, 56)}px;`)
          + ` left: ${Math.min(Math.max(box.x, 16), 360)}px;`
        : `${where?.bottom ? 'bottom: 90px;' : 'top: 64px;'} left: 50%; transform: translateX(-50%);`}">${plate(ok, label, expected, actual)}</div>`);
    await hold(ok ? ms : Math.max(ms, 3500));
    await shown.dispose();
    await renderSteps();
    if (!ok) {
      // The failed take ends on the summary too: what matched, where it stopped, what is left.
      await resultCard(4000, false);
      throw new Error(`DEMO CHECK FAILED: step ${current} "${stepOf(current)?.title}": ${label ? label + ': ' : ''}expected ${expected}, found ${actual}`);
    }
  };

  // The closing cards: each step with its checks, expected against what was on screen, the voice
  // reading the result line; then, when the take went through, what this video does not show and
  // why, the cases of a reason in one block (wt-demo.py lays them out on cards), the voice reading
  // one sentence of how many cases each reason holds over the first card.
  const resultCard = async (ms, read) => {
    if (chip) {
      await chip.dispose();
      chip = null;
    }
    const checks = state.results.flatMap(r => r?.checks || []);
    const met = checks.filter(c => c.ok).length;
    const failed = checks.length > met;
    const steps = state.program.steps.map((s, i) => {
      const done = state.results[i]?.checks || [];
      const mark = !done.length ? '–' : (done.every(c => c.ok) ? '✓' : '✗');
      const lines = done.map(c => `
        <div style="font-size: ${px(15)}; opacity: .8; margin-left: 1.4em; color: ${c.ok ? '#c8f0d4' : '#ffb3b3'};">
          ${c.label ? escape(c.label) + ': ' : ''}expected ${escape(shorten(c.expected, 60))} · ${c.ok ? 'on screen' : 'found'}
          ${escape(shorten(c.actual, 60))} ${c.ok ? '✓' : '✗'}</div>`).join('');
      return `<li style="margin: 8px 0;">${mark} ${escape(s.title)}${done.length ? '' : ' <span style="opacity: .6;">(not reached)</span>'}${lines}</li>`;
    }).join('');
    const headline = `${failed ? `Stopped at step ${current}: ` : ''}${met} of ${checks.length} expectations met`;
    const result = reading => `
      <div style="font-size: ${px(18)}; letter-spacing: .08em; text-transform: uppercase; opacity: .6;">Result</div>
      ${line(reading, 0, `<div style="font-size: ${px(36)}; font-weight: 700; color: ${failed ? '#ff8a8a' : '#7ee2a0'};">${escape(headline)}</div>`)}
      <ul style="list-style: none; font-size: ${px(22)}; margin: 12px 0 0; padding: 0;">${steps}</ul>`;
    await readCard(result, read ? [{ say: `${headline}.` }] : [], read ? state.program.steps.length : 0, ms);
    if (!read)
      return;
    const cards = env.notCoveredCards || [];
    for (const [n, blocks] of cards.entries()) {
      const render = reading => `
        <div style="border: 3px solid ${amber}; border-radius: 12px; padding: 22px 30px;">
          ${line(reading, 0, `<div style="font-size: ${px(28)}; font-weight: 700; color: ${amber};">Not covered in this video, and why${
            cards.length > 1 ? ` <span style="opacity: .6; font-size: ${px(20)};">${n + 1}/${cards.length}</span>` : ''}</div>`, 'margin-bottom: 10px;')}
          ${blocks.map(b => `<div style="margin: ${px(8)} 0 ${px(4)};">
            <div style="font-size: ${px(20)};"><b>${escape(b.why)}</b>
              <span style="opacity: .7;">(${b.count}${b.continued ? ', continued' : ''})</span></div>
            ${b.items.map(m => `<div style="font-size: ${px(15)}; opacity: .8; margin-left: 1.2em;">${escape(shorten(m.what, 110))}${m.reference
              ? ` <span style="font-size: ${px(13)}; opacity: .7; font-family: monospace;">${escape(shorten(m.reference, 80))}</span>` : ''}</div>`).join('')}
          </div>`).join('')}
        </div>`;
      const lines = n === 0 && env.notCoveredSay ? [{ say: env.notCoveredSay }] : [];
      await readCard(render, lines, blocks.length, 2500 + 900 * blocks.length);
    }
  };

  const demo = {
    key: env.key,
    // The env's origin: page.goto(demo.url + '/web')
    url: env.url,
    // Each pane: { page, kind: 'user' | 'mailbox' | 'steps', role }; the first user's page is
    // the scenario's `page`.
    panes,
    // The page of the cast member who plays role.
    page(role) {
      const pane = userPanes.find(p => p.role === role);
      if (!pane)
        throw new Error(`no pane plays ${role}: the cast puts ${userPanes.map(p => p.role).join(', ')} on screen`);
      return pane.page;
    },
    // A cast member: { role, name, login } (login is also the address their mail goes to).
    member(role) {
      const member = castOf(role);
      if (!member)
        throw new Error(`${role} is not in the cast`);
      return { role: member.role, name: member.name, login: member.login };
    },

    // Starts the recording: every pane at its size, 25 fps, with the cursor and a mark where
    // it clicks, each action held for 800 ms. Refuses a user pane that is not logged in as its
    // cast member. Call it once the first screens have loaded.
    async start() {
      for (const pane of userPanes) {
        const info = await pane.page.evaluate(async () => {
          const response = await fetch('/web/session/get_session_info', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: {} }) });
          return (await response.json()).result || {};
        });
        if (info.uid !== castOf(pane.role).uid)
          throw new Error(`DEMO REFUSED: the ${pane.role} pane is logged in as user ${info.uid} (${info.username}), not as its cast member ${castOf(pane.role).login}: a take shows the fictional cast only`);
      }
      await renderSteps();
      await refreshMailbox();
      // The voice's times count from before the panes start: a WebM begins at its first frame,
      // a little after, so a clip lands a frame or two late rather than early.
      t0 = Date.now();
      startedAt = t0;
      await Promise.all(panes.map(p => p.page.screencast.start({
        path: p.video, size: { width: p.width, height: p.height }, fps: 25 })));
      recording = true;
      await Promise.all(panes.map(p => p.page.screencast.showActions({
        duration: 800,
        style: {
          point: 'width: 22px; height: 22px; border-radius: 50%; background: rgba(230, 57, 70, .75)',
          title: 'display: none',
        },
      })));
      await markPanes();
    },

    // Stops the recording; record calls it after the scenario, whatever it did.
    async stop() {
      await Promise.all([...live].map(handle => handle.dispose()));
      if (recording) {
        recording = false;
        await Promise.all(panes.map(p => p.page.screencast.stop().catch(() => {})));
        await Promise.all(panes.map(p => p.page.screencast.hideActions().catch(() => {})));
      }
      await Promise.all(contexts.map(c => c.close().catch(() => {})));
    },

    // The title card: the task key and title, on a test copy. It opens the demo; the voice
    // reads the title.
    async title(title = env.title, ms = 3000) {
      const [clip] = await synth([title]);
      const shown = await showFrame(card(`
        <div style="font-size: ${px(22)}; opacity: .7; margin-bottom: 10px;">${escape(env.key)}</div>
        <div style="font-size: ${px(44)}; font-weight: 700; line-height: 1.2;">${escape(title)}</div>
        <div style="font-size: ${px(20)}; opacity: .7; margin-top: 18px;">Recorded on a test copy, with a fictional cast</div>`));
      await hold(Math.max(ms, play(clip) + 700));
      await shown.dispose();
    },

    // The program card, right after the title: why the change was made, who takes part (the
    // cast), the steps and what each should show, as the demo's data file has them. The voice
    // reads the why, pulsing; the steps stay on screen, silent, a second each, at least two.
    async program(ms) {
      if (ms !== undefined && typeof ms !== 'number')
        throw new Error('demo.program() takes no program: it is in the demo\'s data file (<name>.json, "why" and "steps")');
      const program = state.program;
      const people = program.participants.map(p => `<div>${escape(p.role)} · ${escape(p.name)}</div>`).join('');
      const lines = [{ say: `What this video shows. ${program.why}` }];
      const render = reading => `
        <div style="font-size: ${px(18)}; letter-spacing: .08em; text-transform: uppercase; opacity: .6;">What this video shows</div>
        ${line(reading, 0, `<div style="font-size: ${px(30)}; font-weight: 700;">${escape(program.why)}</div>`, 'margin-bottom: 18px;')}
        <div style="font-size: ${px(18)}; opacity: .6; margin-bottom: 4px;">Who</div>
        <div style="font-size: ${px(22)}; margin-bottom: 16px;">${people}</div>
        <div style="font-size: ${px(18)}; opacity: .6;">Steps</div>
        ${program.steps.map((s, i) => `<div style="padding: 4px 0; margin: 2px 0; font-size: ${px(22)};"><b>${i + 1}. ${escape(s.title)}</b>${s.role
          ? ` <span style="opacity: .6;">(${escape(s.role)})</span>` : ''}
          <div style="opacity: .75; font-size: ${px(18)};">Expected: ${escape(s.expected)}</div></div>`).join('')}`;
      await readCard(render, lines, program.steps.length, ms ?? 4000 + 1500 * program.steps.length);
      await markPanes();
    },

    // Program step n (1-based) begins: the chip "Step n/N · title · role" in the top corner (a
    // long title cut short), the pane of that role framed, the step list and the mailbox brought
    // up to date.
    async begin(n) {
      if (!stepOf(n))
        throw new Error(`demo.begin(${n}): the program has no step ${n}`);
      current = n;
      if (chip)
        await chip.dispose();
      const step = stepOf(n);
      chip = await showFrame(`
        <div style="position: absolute; top: 12px; right: 16px; display: flex; gap: 6px;
          max-width: ${Math.round(frame.width * 0.4)}px; padding: 6px 14px; border-radius: 6px;
          background: rgba(16, 20, 28, .82); color: #fff; ${sans}; font-size: 16px; font-weight: 600;
          white-space: nowrap;">
          <span>Step ${n}/${state.program.steps.length}</span>
          ${step.title ? `<span style="min-width: 0; overflow: hidden; text-overflow: ellipsis; font-weight: 500;">· ${escape(step.title)}</span>` : ''}
          ${step.role ? `<span style="opacity: .7; font-weight: 500;">· ${escape(step.role)}</span>` : ''}</div>`);
      await markPanes();
      await renderSteps();
      await refreshMailbox();
    },

    // A caption at the bottom of the frame, until its dispose(); { pulse: true } while it is read.
    async caption(text, { pulse = false } = {}) {
      return showFrame(`${pulseStyle}
        <div style="position: absolute; bottom: 24px; left: 50%; transform: translateX(-50%);
          max-width: 80%; padding: 12px 32px; background: rgba(0, 0, 0, .85); color: #fff;
          border-radius: 8px; font-size: 22px; font-weight: 600; ${sans}; text-align: center;
          box-shadow: 0 4px 12px rgba(0, 0, 0, .3); ${pulse ? pulsing : ''}">${escape(text)}</div>`);
    },

    // A frame around an element with a label under it, for ms, in the element's pane.
    async callout(locator, text, ms = 2500) {
      const box = await locator.boundingBox();
      return overlay(locator.page(), `
        <div style="position: absolute; top: ${box.y - 4}px; left: ${box.x - 4}px;
          width: ${box.width + 8}px; height: ${box.height + 8}px;
          outline: 3px solid ${red}; border-radius: 6px;"></div>
        <div style="position: absolute; top: ${box.y + box.height + 14}px;
          left: ${box.x + box.width / 2}px; transform: translateX(-50%); padding: 6px 14px;
          background: ${red}; color: #fff; border-radius: 6px; font-size: 16px;
          font-weight: 600; ${sans}; white-space: nowrap;">${escape(text)}</div>`, { duration: ms });
    },

    // One action: the caption stays while it runs and for ms after it. With the voice the caption
    // is read, pulsing, and the action starts a second into the sentence: the viewer hears what
    // happens as it happens. The step goes on until both the sentence and the action are done.
    // A caption names the action it runs; what was there before goes in a step of its own with
    // no action, demo.step(text), read and held without a click.
    // { say } reads other words than the caption shows (a name the voice gets wrong).
    async step(text, action, ms = 1500, { say } = {}) {
      const [clip] = await synth([say || text]);
      const caption = await demo.caption(text, { pulse: Boolean(clip) });
      const began = Date.now();
      const spoken = play(clip);
      if (action) {
        if (spoken)
          await hold(Math.min(leadMs, spoken));
        await action();
      }
      const left = spoken ? spoken + 250 - (Date.now() - began) : 0;
      if (left > 0)
        await hold(left);
      await hold(ms);
      await caption.dispose();
      await refreshMailbox();
    },

    // Lifts the blur from fields a step is about, in every user pane, for the rest of the take.
    async unblur(...names) {
      const css = `${names.map(n => `[name="${n}"]`).join(', ')} { filter: none !important; }`;
      const id = `wt-demo-unblur-${names.join('-')}`;
      for (const pane of userPanes) {
        await pane.page.context().addInitScript({ content: styleScript(id, css) });
        await pane.page.evaluate(styleScript(id, css));
      }
    },

    // Checks what the user sees, and shows it: "Expected: … · On screen: … ✓" on the element.
    // expected: a text the element shows, or the value of the field it is or holds (whitespace
    // squashed; { contains: true } for a part of it), a RegExp, { count: n } elements, or { visible: true | false }. Waits up to
    // timeout for it. A mismatch shows ✗ and stops the take.
    async expect(locator, expected, { label = '', timeout = 5000, contains = false, ms = 2200 } = {}) {
      const read = async () => {
        if (expected && typeof expected === 'object' && !(expected instanceof RegExp)) {
          if ('count' in expected) {
            const count = await locator.count();
            return { ok: count === expected.count, actual: `${count}`, want: `${expected.count}` };
          }
          const visible = await locator.first().isVisible();
          return { ok: visible === expected.visible, actual: visible ? 'shown' : 'not shown', want: expected.visible ? 'shown' : 'not shown' };
        }
        // What the user reads: the element's text, or the value of the field it is (a form in
        // edit mode shows its values in inputs).
        const text = squash(await locator.first().evaluate(element => {
          const values = fields => fields.map(f => f.value).filter(Boolean).join(' ');
          if (element.matches('input, textarea, select'))
            return element.value;
          return element.innerText.trim() || values([...element.querySelectorAll('input, textarea, select')]);
        }, null, { timeout: 1000 }).catch(() => ''));
        const ok = expected instanceof RegExp ? expected.test(text)
          : (contains ? text.includes(squash(expected)) : text === squash(expected));
        return { ok, actual: text || '(nothing)', want: expected instanceof RegExp ? String(expected) : squash(expected) };
      };
      let result = await read();
      for (const until = Date.now() + timeout; !result.ok && Date.now() < until;) {
        await hold(250);
        result = await read();
      }
      await record(result.ok, label, result.want, result.actual, { page: locator.page(), locator }, ms);
    },

    // Checks the recipient's mailbox in Mailpit and shows it, in the mailbox pane when the take
    // has one, else in pane `pane`: the message found, or the empty box when none: true. Mail of
    // this env only (its tag), sent since the take started. The queue sends every minute, so a
    // queued message can take up to two: timeout covers it, settle is how long "no mail" waits.
    // The pane goes back to the page it showed.
    async mailbox({ to, subject = '', none = false, pane, timeout = 150000, settle = 5000, ms = 3500 } = {}) {
      if (!env.mail)
        throw new Error('demo.mailbox: this env sends no mail to Mailpit (wt-start.sh says why)');
      const terms = [env.mail.tag ? `tag:"${env.mail.tag}"` : '', to ? `to:"${to}"` : '', subject ? `subject:"${subject}"` : '']
        .filter(Boolean).join(' ');
      const search = async () => {
        const since = startedAt - 5000;
        return (await searchMail(terms)).filter(m => Date.parse(m.Created) >= since);
      };
      let found = await search();
      if (!none && !found.length) {
        const waiting = await demo.caption('Waiting for the email: the mail queue sends every minute');
        for (const until = Date.now() + timeout; !found.length && Date.now() < until;) {
          await hold(2000);
          found = await search();
        }
        await waiting.dispose();
      } else if (none) {
        await hold(settle);
        found = await search();
      }
      const shown = pane !== undefined ? panes[pane] : (mailboxPane || panes[0]);
      const target = shown.page;
      const back = target.url();
      const message = found[0];
      await target.goto(message ? `${env.mail.url}/view/${message.ID}`
        : `${env.mail.url}/search?q=${encodeURIComponent(terms + ' after:' + new Date(startedAt).toISOString().slice(0, 10))}`);
      await target.waitForLoadState('load');
      await hold(1200);
      const wanted = none ? 'no email' : `an email${subject ? ` "${subject}"` : ''}${to ? ` to ${to}` : ''}`;
      const got = message ? `"${message.Subject}" to ${(message.To || []).map(t => t.Address).join(', ')}` : 'no email';
      try {
        await record(none ? !message : Boolean(message), to ? `Mailbox of ${to}` : 'Mailbox', wanted, got,
          { page: target, bottom: true }, ms);
      } finally {
        await target.goto(back);
        if (shown.kind === 'user')
          await target.locator('.o_action_manager > *').first().waitFor({ timeout: 30000 }).catch(() => {});
      }
      return message || null;
    },

    // The closing card: every program step with its checks, expected against what was on
    // screen, "N of N expectations met", and the block "Not covered in this video, and why".
    // A step with no check fails the take: each expected result is checked.
    async summary(ms = 5000) {
      const unchecked = state.program.steps.findIndex((s, i) => !state.results[i]?.checks?.length);
      if (unchecked >= 0)
        throw new Error(`DEMO CHECK MISSING: step ${unchecked + 1} "${state.program.steps[unchecked].title}" has no check`);
      await resultCard(ms, true);
    },

    // What record keeps of the take: the program and the checks so far (an --append part
    // carries them on), and the voice's cuts and clips of this part.
    state: () => state,
  };
  return demo;
}
