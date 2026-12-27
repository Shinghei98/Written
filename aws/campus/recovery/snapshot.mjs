// One volatile database, one volatile backup. No listener, DSN, export path or cloud client.
import { createHash } from 'node:crypto';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const { PGlite } = await import(pathToFileURL(process.argv[2]).href);
let db = new PGlite();
let backup;
async function digest(blob) {
  return createHash('sha256').update(new Uint8Array(await blob.arrayBuffer())).digest('hex');
}
async function execute({ query, action, checksum }) {
  if (action === 'backup') {
    backup = await db.dumpDataDir('gzip');
    return await digest(backup);
  }
  if (action === 'restore') {
    if (await digest(backup) !== checksum) return false;
    await db.close();
    db = new PGlite({ loadDataDir: backup });
    // The first command in the isolated restore closes every processing gate.
    await db.exec(query);
    return true;
  }
  const results = await db.exec(query);
  return results.findLast(r => r.rows.length)?.rows[0].v ?? null;
}
for await (const line of createInterface({ input: process.stdin })) {
  try {
    console.log(JSON.stringify({ value: await execute(JSON.parse(line)) }));
  } catch (e) {
    console.log(JSON.stringify({ error: e.message, context: e.where }));
    break;
  }
}
await db.close();
