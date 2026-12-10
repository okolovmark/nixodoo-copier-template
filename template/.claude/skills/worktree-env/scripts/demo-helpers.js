// The `demo` object a scenario gets from `wt-browser.sh <slug> record`: the recording in the
// demo format, its cards (title, program, summary), the step chip, captions, callouts, the
// checks of what the user sees, and the recipient's mailbox. One async function expression:
// record calls it with the page and its env (key, url, frame, panes, mail, state) and passes
// the result on.
//
// A demo is a recorded scenario test: the program lists the task's UI test cases as steps,
// each with its expected result, and every step checks that result on screen or in the
// mailbox. A check that fails stops the take (record keeps it as <KEY>_demo.failed.mp4).
//
// Two users side by side (record --with <label>): demo.panes[1] is the second user's page,
// a second browser context with that session's login. Frame 1920x1080, two 960x1080 panes,
// both recorded at once and joined side by side; a card or a caption spans the whole frame,
// drawn on each pane with its share of it.
async (page, env) => {
  // Single quotes only: it goes inside style="...".
  const sans = "font-family: system-ui, -apple-system, 'Segoe UI', sans-serif";
  const green = '#2a9d55';
  const red = '#e63946';
  const accent = '#3a6ff7';
  const escape = text => String(text).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
  const squash = text => String(text ?? '').replace(/\s+/g, ' ').trim();
  const shorten = (text, max = 70) => (text.length > max ? text.slice(0, max - 1) + '…' : text);

  const frame = env.frame;
  // Card text grows with the frame: px at 1280x720, half as much again at 1920x1080.
  const px = n => `${Math.round(n * frame.height / 720)}px`;
  const panes = [{ page, offset: 0, ...env.panes[0] }];
  let secondContext = null;
  const savedViewport = page.viewportSize();
  if (env.panes.length > 1) {
    const browser = page.context().browser();
    if (!browser)
      throw new Error('the session browser cannot open a second context: record --with needs a browser of its own');
    const allowed = env.allowedOrigins.map(o => new RegExp('^' + o.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]*') + '(/|$)'));
    secondContext = await browser.newContext({
      storageState: env.panes[1].storageState,
      viewport: { width: env.panes[1].width, height: env.panes[1].height },
    });
    // The env's own origins only, as the CLI holds its sessions (wt-browser.sh, allowedOrigins).
    await secondContext.route('**/*', route =>
      allowed.some(a => a.test(route.request().url())) ? route.continue() : route.abort('blockedbyclient'));
    panes.push({ page: await secondContext.newPage(), offset: env.panes[0].width, ...env.panes[1] });
    await page.setViewportSize({ width: env.panes[0].width, height: env.panes[0].height });
  }

  let recording = false;
  const state = env.state || { program: null, results: [] };
  let current = 0;          // the program step under way, 1-based; 0 before the first
  let cast = [];            // the role in each pane
  let castChosen = false;   // demo.cast(roles) named them
  let startedAt = Date.now();  // mail older than the take does not count
  let chip = null;
  let paneMarks = null;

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
  // An overlay on every pane, each showing its share of a frame-wide layer. A pane shows the
  // part of the frame it covers: the layer is shifted left by the pane's offset.
  const showFrame = async (html, options) => {
    const shown = await Promise.all(panes.map(p => overlay(p.page, `
      <div style="position: absolute; left: ${-p.offset}px; top: 0; width: ${frame.width}px;
        height: ${frame.height}px; pointer-events: none;">${html}</div>`, options)));
    return { dispose: async () => { await Promise.all(shown.map(s => s.dispose())); } };
  };
  const hold = ms => page.waitForTimeout(ms);
  const card = (inner) => `
    <div style="position: absolute; inset: 0; background: #10141c; color: #fff; ${sans};
      display: flex; align-items: center; justify-content: center;">
      <div style="max-width: ${Math.round(frame.width * 0.72)}px;">${inner}</div></div>`;
  const plate = (ok, label, expected, actual) => `
    <div style="padding: 10px 18px; background: ${ok ? green : red}; color: #fff; border-radius: 8px;
      ${sans}; font-size: 17px; font-weight: 600; box-shadow: 0 4px 12px rgba(0, 0, 0, .3);
      max-width: 820px;">
      ${label ? `<div style="font-size: 14px; opacity: .85; margin-bottom: 2px;">${escape(label)}</div>` : ''}
      Expected: ${escape(shorten(expected))} &nbsp;·&nbsp; ${ok ? 'On screen' : 'Found'}: ${escape(shorten(actual))}
      &nbsp;${ok ? '✓' : '✗'}</div>`;
  const stepOf = n => state.program && state.program.steps[n - 1];
  const participant = role => (state.program?.participants || []).find(p => p.role === role);

  // Pane labels in a side-by-side take: role and name over each pane, the acting one framed.
  const markPanes = async () => {
    if (panes.length < 2)
      return;
    if (paneMarks)
      await paneMarks.dispose();
    const acting = stepOf(current)?.role;
    const shown = await Promise.all(panes.map((p, i) => {
      const role = cast[i];
      const who = participant(role);
      const active = acting && role === acting;
      return overlay(p.page, `
        ${active ? `<div style="position: absolute; inset: 0; border: 5px solid ${accent};"></div>`
          : (acting ? '<div style="position: absolute; inset: 0; background: rgba(16, 20, 28, .38);"></div>' : '')}
        <div style="position: absolute; top: 10px; left: 50%; transform: translateX(-50%);
          padding: 6px 16px; border-radius: 6px; ${sans}; font-size: 16px; font-weight: 600;
          background: ${active ? accent : 'rgba(16, 20, 28, .8)'}; color: #fff; white-space: nowrap;">
          ${escape(role || `Pane ${i + 1}`)}${who?.name ? ' · ' + escape(who.name) : ''}</div>`);
    }));
    paneMarks = { dispose: async () => { await Promise.all(shown.map(s => s.dispose())); } };
  };

  const record = async (ok, label, expected, actual, where, ms) => {
    if (!current)
      throw new Error('a check before demo.begin(1): every check belongs to a program step');
    state.results[current - 1] = state.results[current - 1] || { checks: [] };
    state.results[current - 1].checks.push({ label, expected, actual, ok });
    const target = where?.page || page;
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
    if (!ok) {
      // The failed take ends on the summary too: what matched, where it stopped, what is left.
      await resultCard(4000);
      throw new Error(`DEMO CHECK FAILED: step ${current} "${stepOf(current)?.title}": ${label ? label + ': ' : ''}expected ${expected}, found ${actual}`);
    }
  };

  // The closing card: each step with its checks, expected against what was on screen.
  const resultCard = async ms => {
    if (chip) {
      await chip.dispose();
      chip = null;
    }
    const checks = state.results.flatMap(r => r?.checks || []);
    const met = checks.filter(c => c.ok).length;
    const failed = checks.length > met;
    const rows = state.program.steps.map((s, i) => {
      const done = state.results[i]?.checks || [];
      const mark = !done.length ? '–' : (done.every(c => c.ok) ? '✓' : '✗');
      const lines = done.map(c => `
        <div style="font-size: ${px(16)}; opacity: .8; margin-left: 1.4em; color: ${c.ok ? '#c8f0d4' : '#ffb3b3'};">
          ${c.label ? escape(c.label) + ': ' : ''}expected ${escape(shorten(c.expected, 60))} · ${c.ok ? 'on screen' : 'found'}
          ${escape(shorten(c.actual, 60))} ${c.ok ? '✓' : '✗'}</div>`).join('');
      return `<li style="margin: 8px 0;">${mark} ${escape(s.title)}${done.length ? '' : ' <span style="opacity: .6;">(not reached)</span>'}${lines}</li>`;
    }).join('');
    const shown = await showFrame(card(`
      <div style="font-size: ${px(18)}; letter-spacing: .08em; text-transform: uppercase; opacity: .6;">Result</div>
      <div style="font-size: ${px(36)}; font-weight: 700; margin: 8px 0 20px; color: ${failed ? '#ff8a8a' : '#7ee2a0'};">
        ${failed ? `Stopped at step ${current}: ` : ''}${met} of ${checks.length} expectations met</div>
      <ul style="list-style: none; font-size: ${px(22)}; margin: 0; padding: 0;">${rows}</ul>`));
    await hold(ms);
    await shown.dispose();
  };

  const demo = {
    key: env.key,
    // The env's origin: page.goto(demo.url + '/web')
    url: env.url,
    // Each pane: { page }. One pane, or two with record --with <label>.
    panes,

    // Starts the recording: every pane at its size, 25 fps, with the cursor and a mark where
    // it clicks, each action held for 800 ms. Call it once the first screens have loaded.
    async start() {
      await Promise.all(panes.map(p => p.page.screencast.start({
        path: p.video, size: { width: p.width, height: p.height }, fps: 25 })));
      recording = true;
      startedAt = Date.now();
      await Promise.all(panes.map(p => p.page.screencast.showActions({
        duration: 800,
        style: {
          point: 'width: 22px; height: 22px; border-radius: 50%; background: rgba(230, 57, 70, .75)',
          title: 'display: none',
        },
      })));
      if (state.program)
        demo.cast();
      await markPanes();
    },

    // Stops the recording; record calls it after the scenario, whatever it did.
    async stop() {
      // The roles this part showed: a part that follows starts its panes with the next ones.
      state.shown = [...new Set([...(state.shown || []), ...cast])];
      await Promise.all([...live].map(handle => handle.dispose()));
      if (recording) {
        recording = false;
        await Promise.all(panes.map(p => p.page.screencast.stop().catch(() => {})));
        await Promise.all(panes.map(p => p.page.screencast.hideActions().catch(() => {})));
      }
      if (secondContext) {
        await secondContext.close().catch(() => {});
        secondContext = null;
        if (savedViewport)
          await page.setViewportSize(savedViewport).catch(() => {});
      }
    },

    // The title card: the task key and title, on a test copy. It opens the demo.
    async title(title, ms = 3000) {
      const shown = await showFrame(card(`
        <div style="font-size: ${px(22)}; opacity: .7; margin-bottom: 10px;">${escape(env.key)}</div>
        <div style="font-size: ${px(44)}; font-weight: 700; line-height: 1.2;">${escape(title)}</div>
        <div style="font-size: ${px(20)}; opacity: .7; margin-top: 18px;">Recorded on a test copy</div>`));
      await hold(ms);
      await shown.dispose();
    },

    // The program card, right after the title: why the change was made, who takes part, the
    // steps and what each should show. program = {
    //   why: 'one line',
    //   participants: [{ role: 'Accountant', name: 'A. User' }, ...],
    //   steps: [{ title: 'Register the payment', expected: 'The invoice shows Paid', role: 'Accountant' }, ...],
    // }. An --append part gets the program and the checks so far from the part before: it
    // calls demo.program only to show the card again.
    async program(program, ms) {
      // The same program again keeps the checks so far; another one starts over.
      if (JSON.stringify(state.program) !== JSON.stringify(program)) {
        state.results = [];
        state.shown = [];
      }
      state.program = program;
      if (!castChosen)
        cast = [];
      demo.cast();
      const steps = program.steps.map((s, i) => `
        <li style="margin: 6px 0;"><b>${escape(s.title)}</b>${s.role ? ` <span style="opacity: .6;">(${escape(s.role)})</span>` : ''}
          <div style="opacity: .75; font-size: ${px(18)};">Expected: ${escape(s.expected)}</div></li>`).join('');
      const people = (program.participants || []).map(p =>
        `<div>${escape(p.role)}${p.name ? ' · ' + escape(p.name) : ''}</div>`).join('');
      const shown = await showFrame(card(`
        <div style="font-size: ${px(18)}; letter-spacing: .08em; text-transform: uppercase; opacity: .6;">What this video shows</div>
        <div style="font-size: ${px(30)}; font-weight: 700; margin: 8px 0 22px;">${escape(program.why)}</div>
        <div style="font-size: ${px(18)}; opacity: .6; margin-bottom: 4px;">Who</div>
        <div style="font-size: ${px(22)}; margin-bottom: 18px;">${people}</div>
        <div style="font-size: ${px(18)}; opacity: .6;">Steps</div>
        <ol style="font-size: ${px(22)}; margin: 6px 0 0; padding-left: 28px;">${steps}</ol>`));
      await hold(ms ?? 4000 + 1500 * program.steps.length);
      await shown.dispose();
      await markPanes();
    },

    // Which role is in which pane, left to right: by default the participants in the order
    // the program lists them, those no earlier part showed first.
    cast(...roles) {
      if (roles.length) {
        cast = roles;
        castChosen = true;
      } else if (!cast.length && state.program) {
        const all = (state.program.participants || []).map(p => p.role);
        const shown = state.shown || [];
        cast = [...all.filter(r => !shown.includes(r)), ...all.filter(r => shown.includes(r))].slice(0, panes.length);
      }
      return cast;
    },

    // Program step n (1-based) begins: the chip "Step n/N · role" in the top corner, and the
    // pane of that role framed.
    async begin(n) {
      if (!stepOf(n))
        throw new Error(`demo.begin(${n}): the program has no step ${n}`);
      current = n;
      if (chip)
        await chip.dispose();
      const step = stepOf(n);
      chip = await showFrame(`
        <div style="position: absolute; top: 12px; right: 16px; padding: 6px 14px; border-radius: 6px;
          background: rgba(16, 20, 28, .82); color: #fff; ${sans}; font-size: 16px; font-weight: 600;">
          Step ${n}/${state.program.steps.length}${step.role ? ' · ' + escape(step.role) : ''}</div>`);
      await markPanes();
    },

    // A caption at the bottom of the frame, until its dispose().
    async caption(text) {
      return showFrame(`
        <div style="position: absolute; bottom: 24px; left: 50%; transform: translateX(-50%);
          max-width: 80%; padding: 12px 32px; background: rgba(0, 0, 0, .85); color: #fff;
          border-radius: 8px; font-size: 22px; font-weight: 600; ${sans}; text-align: center;
          box-shadow: 0 4px 12px rgba(0, 0, 0, .3);">${escape(text)}</div>`);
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

    // One action: the caption stays while it runs and for ms after it.
    async step(text, action, ms = 1500) {
      const caption = await demo.caption(text);
      if (action)
        await action();
      await page.waitForTimeout(ms);
      await caption.dispose();
    },

    // Checks what the user sees, and shows it: "Expected: … · On screen: … ✓" on the element.
    // expected: a text the element shows (whitespace squashed; { contains: true } for a part
    // of it), a RegExp, { count: n } elements, or { visible: true | false }. Waits up to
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
        const text = squash(await locator.first().innerText({ timeout: 1000 }).catch(() => ''));
        const ok = expected instanceof RegExp ? expected.test(text)
          : (contains ? text.includes(squash(expected)) : text === squash(expected));
        return { ok, actual: text || '(nothing)', want: expected instanceof RegExp ? String(expected) : squash(expected) };
      };
      let result = await read();
      for (const until = Date.now() + timeout; !result.ok && Date.now() < until;) {
        await page.waitForTimeout(250);
        result = await read();
      }
      await record(result.ok, label, result.want, result.actual, { page: locator.page(), locator }, ms);
    },

    // Checks the recipient's mailbox in Mailpit and shows it in a pane: the message found, or
    // the empty box when none: true. Mail of this env only (its tag), sent since the take
    // started. The queue sends every minute, so a queued message can take up to two: timeout
    // covers it, settle is how long "no mail" waits. The pane goes back to the page it showed.
    async mailbox({ to, subject = '', none = false, pane = 0, timeout = 150000, settle = 5000, ms = 3500 } = {}) {
      if (!env.mail)
        throw new Error('demo.mailbox: this env sends no mail to Mailpit (wt-start.sh says why)');
      const terms = [env.mail.tag ? `tag:"${env.mail.tag}"` : '', to ? `to:"${to}"` : '', subject ? `subject:"${subject}"` : '']
        .filter(Boolean).join(' ');
      const search = async () => {
        const response = await fetch(`${env.mail.api}/api/v1/search?query=${encodeURIComponent(terms)}`);
        if (!response.ok)
          throw new Error(`demo.mailbox: Mailpit answered ${response.status}`);
        const since = startedAt - 5000;
        return ((await response.json()).messages || []).filter(m => Date.parse(m.Created) >= since);
      };
      let found = await search();
      if (!none && !found.length) {
        const waiting = await demo.caption('Waiting for the email: the mail queue sends every minute');
        for (const until = Date.now() + timeout; !found.length && Date.now() < until;) {
          await page.waitForTimeout(2000);
          found = await search();
        }
        await waiting.dispose();
      } else if (none) {
        await page.waitForTimeout(settle);
        found = await search();
      }
      const target = panes[pane].page;
      const back = target.url();
      const message = found[0];
      await target.goto(message ? `${env.mail.url}/view/${message.ID}`
        : `${env.mail.url}/search?q=${encodeURIComponent(terms + ' after:' + new Date(startedAt).toISOString().slice(0, 10))}`);
      await target.waitForLoadState('load');
      await target.waitForTimeout(1200);
      const wanted = none ? 'no email' : `an email${subject ? ` "${subject}"` : ''}${to ? ` to ${to}` : ''}`;
      const got = message ? `"${message.Subject}" to ${(message.To || []).map(t => t.Address).join(', ')}` : 'no email';
      try {
        await record(none ? !message : Boolean(message), to ? `Mailbox of ${to}` : 'Mailbox', wanted, got,
          { page: target, bottom: true }, ms);
      } finally {
        await target.goto(back);
        await target.locator('.o_action_manager > *').first().waitFor({ timeout: 30000 }).catch(() => {});
      }
      return message || null;
    },

    // The closing card: every program step with its checks, expected against what was on
    // screen, and "N of N expectations met". A step with no check fails the take: each
    // expected result is checked.
    async summary(ms = 5000) {
      if (!state.program)
        throw new Error('demo.summary: no program (demo.program)');
      const unchecked = state.program.steps.findIndex((s, i) => !state.results[i]?.checks?.length);
      if (unchecked >= 0)
        throw new Error(`DEMO CHECK MISSING: step ${unchecked + 1} "${state.program.steps[unchecked].title}" has no check`);
      await resultCard(ms);
    },

    // What an --append part carries on: the program and the checks so far.
    state: () => state,
  };
  return demo;
}
