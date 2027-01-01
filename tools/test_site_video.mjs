// Run against a local 'wrangler dev' or the deployed site.
// node tools/test_site_video.mjs http://127.0.0.1:8787
import { readFile } from 'node:fs/promises';
import assert from 'node:assert/strict';

const path = '/assets/demo/if-they-knew-you.mp4';
const url = new URL(path, process.argv[2]);
const bytes = await readFile(new URL('../web' + path, import.meta.url));
const size = bytes.length;
const head = await fetch(url, {method:'HEAD'});
console.log('Metadata', head.status, head.headers.get('content-length'), head.headers.get('accept-ranges'));
assert.equal(head.status, 200);
assert.equal(head.headers.get('content-type'), 'video/mp4');
assert.equal(Number(head.headers.get('content-length')), size);
assert.equal(head.headers.get('accept-ranges'), 'bytes');

for (const [range, start, end] of [
  ['0-1', 0, 1],
  ['0-', 0, size-1],
  ['11000012-11010233', 11000012, 11010233],
  ['-516', size-516, size-1],
  [size-412+'-', size-412, size-1],
  [size+'-', null, null],
]) {
  const reply = await fetch(url, {headers: {Range:'bytes='+range}, signal: AbortSignal.timeout(40000)});
  console.log(range, reply.status, reply.headers.get('content-range'), reply.headers.get('content-length'));
  if (start === null) {
    assert.equal(reply.status, 416);
    assert.equal(reply.headers.get('content-range'), 'bytes */' + size);
  } else {
    assert.equal(reply.status, 206);
    assert.equal(reply.headers.get('content-range'), 'bytes ' + start + '-' + end + '/' + size);
    assert.equal(Number(reply.headers.get('content-length')), end-start+1);
    const actual = Buffer.from(await reply.arrayBuffer());
    assert.ok(bytes.subarray(start, end+1).equals(actual), 'Video bytes differ');
  }
}

// Also verify each request used by native HLS playback against the packaged bytes.
const html = await readFile(new URL('../web/en-us/index.html', import.meta.url), 'utf8');
const stream = html.match(/data-stream="([^"]+)"/)[1];
const manifest = new URL('../web' + stream, import.meta.url);
const playlist = await readFile(manifest, 'utf8');
const files = [
  manifest.pathname.split('/').pop(),
  playlist.match(/#EXT-X-MAP:URI="([^"]+)"/)[1],
  ...playlist.split('\n').filter(line => line.endsWith('.m4s')),
];
assert.ok(files.length > 2 && playlist.includes('#EXT-X-ENDLIST'));
const mediaURL = new URL(stream, url);
for (let i = 0; i < files.length; i += 4) {
  await Promise.all(files.slice(i, i + 4).map(async name => {
    const res = await fetch(new URL(name, mediaURL), {signal: AbortSignal.timeout(30000)});
    assert.equal(res.status, 200, name);
    if (name.endsWith('.m3u8')) assert.match(res.headers.get('content-type'), /mpegurl/i);
    const expected = await readFile(new URL(name, manifest));
    assert.ok(expected.equals(Buffer.from(await res.arrayBuffer())), name + ' differs');
  }));
}
console.log('HLS manifest, initialization file and', files.length - 2, 'segments match.');
