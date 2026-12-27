const { chromium } = require('playwright');
const fs = require('node:fs/promises');

async function capture(run, options = {}) {
  await fs.mkdir('preview', { recursive: true });
  const viewport = options.viewport || { width: 1440, height: 900 };
  const browser = await chromium.launch({ channel: 'chrome' });
  const context = await browser.newContext({
    viewport,
    ...options,
    recordVideo: { dir: 'recordings', size: viewport },
  });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(18000);
    const snap = async (name, target = page) => {
      await target.evaluate(() => document.fonts.ready);
      await target.screenshot({ path: 'preview/' + name + '.png', animations: 'disabled' });
    };
    const pause = (delay = 2250) => page.waitForTimeout(delay);
    const goto = async (url, target = page) => {
      const response = await target.goto(url, { waitUntil: 'domcontentloaded', timeout: 35000 });
      if (!response?.ok()) throw new Error('HTTP ' + response?.status() + ' at ' + url);
    };
    await run({ page, browser, context, snap, pause, goto });
    await context.close();
    await page.video().saveAs('recordings/walkthrough.webm');
  } finally {
    await browser.close();
  }
}

function runCapture(run, options) {
  capture(run, options).catch(error => {
    console.error(error);
    process.exitCode = 1;
  });
}

module.exports = { runCapture };
