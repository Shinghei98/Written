// Only the film needs a byte-range response. Leave redirects, 404s and
// other assets with the site's existing static asset handler.
const movie = "/assets/demo/if-they-knew-you.mp4";

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== movie ||
        !["GET", "HEAD"].includes(request.method)) {
      return env.ASSETS.fetch(request);
    }

    const range = request.headers.get("Range");
    const read = new Request(request);
    read.headers.delete("Range");
    read.headers.delete("If-Range");
    const file = await env.ASSETS.fetch(read);
    if (file.status !== 200) return file;

    const headers = new Headers(file.headers);
    // The static binding can omit Content-Length, including on HEAD.
    // Keep the fallback in sync with the shipped export via tools/test_site_video.mjs.
    const length = Number(headers.get("Content-Length")) || 23397743;
    headers.set("Content-Length", String(length));

    headers.set("Accept-Ranges", "bytes");

    const validator = request.headers.get("If-Range");
    const match = /^bytes=(\d*)-(\d*)$/i.exec(range || "");
    if (request.method === "HEAD" || !match || (!match[1] && !match[2]) ||
        (validator && validator !== headers.get("ETag"))) {
      return new Response(file.body, { headers });
    }

    const start = match[1] ? Number(match[1]) : Math.max(0, length - Number(match[2]));
    const end = match[1] && match[2] ? Math.min(Number(match[2]), length - 1) : length - 1;
    if (start >= length || end < start) {
      await file.body.cancel();
      headers.delete("Content-Length");
      headers.set("Content-Range", "bytes */" + length);
      return new Response(null, { status: 416, headers });
    }

    const count = end - start + 1;
    headers.set("Content-Length", String(count));
    headers.set("Content-Range", "bytes " + start + "-" + end + "/" + length);
    if (count === length) return new Response(file.body, { status: 206, headers });

    // Stream just the requested interval. The fixed length lets the browser
    // see Content-Length without buffering the entire movie on the Worker.
    const stream = new FixedLengthStream(count);
    copyRange(file.body, stream.writable, start, end);
    return new Response(stream.readable, { status: 206, headers });
  },
};

async function copyRange(body, output, start, end) {
  const writer = output.getWriter();
  let offset = 0;
  try {
    for await (const chunk of body) {
      const next = offset + chunk.byteLength;
      if (next > start) {
        await writer.write(chunk.subarray(Math.max(0, start - offset), end + 1 - offset));
      }
      if (next > end) break;
      offset = next;
    }
    await writer.close();
  } catch (error) {
    // A user can seek again or close the page before this request finishes.
    await writer.abort(error).catch(() => {});
  }
}
