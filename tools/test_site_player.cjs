// With Playwright available, run node tools/test_site_player.cjs <site origin>.
// Simulate a play request that never starts, then verify a real retry.
const { webkit, chromium, devices } = require('playwright');
const assert = require('node:assert/strict');
const origin = process.argv[2];
const filmURL = /\.(m3u8|m4s|mp4)(\?|$)/;

async function test(engine, failure) {
  const browser = await engine.launch({ headless: true });
  try {
    const page = await browser.newPage({ ...devices['iPhone 15'], reducedMotion: 'reduce' });
    const requests = [];
    page.on('request', r => { if (filmURL.test(r.url())) requests.push(r.url()); });
    await page.goto(new URL('/en-us/#why', origin).href);
    await page.evaluate(mode => {
      const play = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function () {
        HTMLMediaElement.prototype.play = play;
        if (mode === 'reject') return Promise.reject(new DOMException('Test', 'NotAllowedError'));
        this.dispatchEvent(new Event('play'));
        return new Promise(() => {});
      };
    }, failure);
    const film = page.locator('#demo'), help = page.locator('.film-help');
    const start = page.locator('.play-film');
    await start.waitFor({ state: 'visible' });
    assert.equal(requests.length, 0, 'Media requested before the tap');
    await start.tap();
    await help.waitFor({state:'visible',timeout: failure === 'stall' ? 12000 : 3000});
    assert.equal(await film.evaluate(v => v.currentTime), 0);
    const src = await film.getAttribute('src');
    const link = await help.locator('a').getAttribute('href');
    assert.match(link, /\.mp4(\?|$)/);
    if (engine === webkit) assert.match(src, /\.m3u8$/);
    if (engine === chromium) assert.equal(src, link);
    await help.locator('button').tap();
    await page.waitForFunction(() => document.querySelector('#demo').currentTime > .5, null, { timeout: 25000 });
    assert.equal(await film.getAttribute('src'), link);
    assert.equal(await help.isVisible(), false);
    assert.ok(await film.evaluate(v => v.videoWidth === 1920 && v.controls));
    assert.ok(requests.some(s => s.includes('.mp4')));
    console.log(engine.name(), failure, 'recovered from 0:00 using the MP4');
    await page.reload();
    await start.tap();
    await page.waitForFunction(() => document.querySelector('#demo').currentTime > .5, null, {timeout: 25000});
    assert.equal(await film.getAttribute('src'), src);
    assert.equal(await film.evaluate(v => v.videoHeight), 1080);
    assert.equal(await help.isVisible(), false);
    // A short jump followed by a reverse seek can fail even when startup works.
    await film.evaluate(v => { v.pause(); v.currentTime = 17.35; });
    await page.waitForFunction(() => {
      const v = document.querySelector('#demo');
      return !v.seeking && v.readyState >= 2 && Math.abs(v.currentTime - 17.35) < .1;
    });
    await film.evaluate(v => { v.currentTime = 2.25; return v.play(); });
    await page.waitForFunction(() => {
      const v = document.querySelector('#demo');
      return !v.seeking && v.currentTime > 2.6 && v.currentTime < 10;
    });
    console.log(engine.name(), '1080p playback and backward seek passed', src);
  } finally {
    await browser.close();
  }
}

(async () => {
  await test(webkit, 'stall');
  await test(chromium, 'reject');
})();
