// Reference demo scenario for `wt-browser.sh <slug> record <scenario.js> <KEY>`. Copy
// it and demo-scenario.json, its data, to .worktrees/_env/<slug>/browser/<KEY>_demo.js and
// <KEY>_demo.json, and replace the data and the steps.
//
// One async function expression, called with the first cast member's page and `demo`
// (demo-helpers.js). It runs in playwright-cli's run-code sandbox: no require, no process, no
// files.
// - A demo is a recorded scenario test of the task's UI test cases on a fictional cast. The
//   data file holds what the take is about: the title, the why, the cast (role, a made-up name,
//   groups, an employee or not), the steps in the order a user meets them, each with its
//   expected result and the ids of the test cases it covers, and the task's test cases as the
//   ticket has them (id, name, state, kind, reference). record makes the cast's users in the
//   session DB and logs each pane in as its member: the scenario never logs in, and no real
//   account comes into a take. Every case no step covers is listed on the summary card, "Not
//   covered in this video, and why"; notCovered gives a reason the case cannot tell.
// - Each step checks its expected result where the user sees it: demo.expect on the screen,
//   demo.mailbox in the recipient's mailbox. Never through RPC or the database. A check that
//   fails stops the take.
// - It prepares its own starting data before demo.start(), off camera, through the UI of a
//   cast member: records of the cast, with made-up names. Lists are filtered to them (search
//   the cast's name), so no real record comes into the frame. A second take needs nothing an
//   earlier one left.
// - Navigate through menus and clicks: page.goto() with only a new #hash does not route the
//   web client.
// - Locators are the ones the validation run used (roles, titles, labels; `generate-locator`
//   prints one for a snapshot ref). Wait for what the next step reads, not for a timeout.
// - The data's texts and the captions are plain English for the people who asked for the
//   change: what they see and why it matters, no model, field or module names. The
//   voice reads the title, the why, each caption as its action runs, the result line and one
//   sentence on what is not covered: a caption names the action it runs (what was there
//   before goes in a step of its own with no action, demo.step(text)), and one whose words
//   the voice gets wrong carries { say: '...' }.
async (page, demo) => {
  await page.getByTitle('Home Menu').waitFor();

  await demo.start();
  await demo.title();
  await demo.program();

  await demo.begin(1);
  await demo.step('Open the Sales app from the home menu', async () => {
    await page.getByTitle('Home Menu').click();
    await page.getByRole('menuitem', { name: 'Sales', exact: true }).click();
    await page.locator('.o_list_view, .o_kanban_view').first().waitFor();
  });
  await demo.expect(page.locator('.o_control_panel .breadcrumb'), /Quotations|Orders/, { label: 'Sales app' });

  await demo.begin(2);
  await demo.step('Search for the orders of our made-up customer', async () => {
    await page.locator('.o_searchview_input').fill('Demo Customer');
    await page.keyboard.press('Enter');
  });
  // A text check: the exact text, { contains: true } for a part of it, or a RegExp.
  await demo.expect(page.locator('.o_searchview_facet'), 'Demo Customer', { contains: true, label: 'Filter' });

  // A step that sends mail checks the recipient's mailbox, a cast member's address:
  //   await demo.mailbox({ to: demo.member('Sales Manager').login, subject: 'S00042' });
  //   await demo.mailbox({ to: demo.member('Sales Manager').login, none: true });   // no mail goes out
  await demo.summary();
}
