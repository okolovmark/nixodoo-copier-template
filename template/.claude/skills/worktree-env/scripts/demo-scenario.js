// Reference demo scenario for `wt-browser.sh <slug> record <scenario.js> <KEY>`. Copy it to
// .worktrees/_env/<slug>/browser/<KEY>_demo.js and replace the program and the steps.
//
// One async function expression, called with the session's page and `demo` (demo-helpers.js).
// It runs in playwright-cli's run-code sandbox: no require, no process, no files.
// - A demo is a recorded scenario test of the task's UI test cases: the program lists them as
//   steps in the order a user meets them, each with its expected result, and each step checks
//   that result where the user sees it: demo.expect on the screen, demo.mailbox in the
//   recipient's mailbox. Never through RPC or the database. A check that fails stops the take.
// - The session is open and logged in as the role's user before record runs; the scenario
//   never logs in, so no password is written here. A second user side by side is
//   `record ... --with <label>`: demo.panes[1].page is that user's page, logged in by its own
//   session (--as <label>).
// - It prepares its own starting data before demo.start(), off camera, through the UI or
//   page.request to the session's RPC: a second take needs nothing an earlier one left. Data
//   a check reads (a recipient's address, a name) is new to the take.
// - Navigate through menus and clicks: page.goto() with only a new #hash does not route the
//   web client.
// - Locators are the ones the validation run used (roles, titles, labels; `generate-locator`
//   prints one for a snapshot ref). Wait for what the next step reads, not for a timeout.
// - The program, captions and checks are plain English for the people who asked for the
//   change: what they see and why it matters, no model, field or module names.
async (page, demo) => {
  await page.goto(demo.url + '/web');
  await page.getByTitle('Home Menu').waitFor();

  await demo.start();
  await demo.title('Sales orders at a glance');
  await demo.program({
    why: 'A sales manager sees every order and where it stands without asking anyone',
    participants: [{ role: 'Sales Manager', name: 'A. Manager' }],
    steps: [
      { title: 'Open the Sales app', expected: 'The list shows quotations and orders', role: 'Sales Manager' },
      { title: 'Open an order', expected: 'The status bar shows where the order stands', role: 'Sales Manager' },
    ],
  });

  await demo.begin(1);
  await demo.step('Open the Sales app from the home menu', async () => {
    await page.getByTitle('Home Menu').click();
    await page.getByRole('menuitem', { name: 'Sales', exact: true }).click();
    await page.locator('.o_list_view .o_data_row').first().waitFor();
  });
  await demo.expect(page.locator('.o_list_view .o_data_row').first(), { visible: true }, { label: 'Order list' });

  await demo.begin(2);
  await demo.step('Open an order to see its details', async () => {
    await page.locator('.o_list_view .o_data_row .o_data_cell').first().click();
    await page.locator('.o_form_view .o_statusbar_status').waitFor();
  });
  // A text check: the exact text, { contains: true } for a part of it, or a RegExp.
  await demo.expect(page.locator('.o_statusbar_status .o_arrow_button_current'), /\S/, { label: 'Order status' });

  // A step that sends mail checks the recipient's mailbox:
  //   await demo.mailbox({ to: 'customer@example.com', subject: 'S00042' });
  //   await demo.mailbox({ to: 'customer@example.com', none: true });   // no mail goes out
  await demo.summary();
}
