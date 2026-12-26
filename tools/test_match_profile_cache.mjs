// Run with Node and @electric-sql/pglite, or pass its local dist/index.js as argv[2].
// Isolated in-memory PostgreSQL. No Supabase connection, current account or production data.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
const { PGlite } = await import(process.argv[2] ?? "@electric-sql/pglite");
const db = new PGlite();
const dir = fileURLToPath(new URL("../supabase/migrations/", import.meta.url));
function migration(id) {
    const names = readdirSync(dir).filter(path => path.startsWith(id + "_"));
    assert.equal(names.length, 1);
    return readFileSync(dir + names[0], "utf8");
}
function part(sql, from, until) {
    const start = sql.indexOf(from);
    const end = sql.indexOf(until, start);
    assert(start >= 0 && end > start);
    return sql.slice(start, end);
}
const me = "'10000000-0000-4000-8000-000000000001'";
const other = "'20000000-0000-4000-8000-000000000002'";
const cache = migration("0485");
const query = async sql => (await db.query(sql)).rows;
const read = () => query(`select terms,photo_paths from public.match_card(${other})`);
const fill = () => query(`select terms from public.match_caption_terms(${other})`);
const builds = async () => (await query("select count(*)::int n from calls"))[0].n;
try {
    await db.exec(`
        create role authenticated; create role anon; create role service_role;
        create schema auth; create schema private; create schema semantic_private;
        create table auth.users(id uuid primary key);
        insert into auth.users values (${me}),(${other});
        create function auth.uid() returns uuid language sql as 'select ${me.replaceAll("'","''")}::uuid';
        create table public.likes(liker_id uuid, liked_id uuid, status text);
        create table public.conversations(user_a uuid,user_b uuid);
        create table public.blocks(blocked boolean);
        create function private.is_blocked(uuid,uuid) returns boolean language sql
          as 'select exists(select 1 from public.blocks)';
        create table public.discovery_cards(user_id uuid primary key, display_name text, age integer,
          district text, photo_seeds int[], photo_paths text[], interests jsonb, domains jsonb, top_subjects jsonb);
        insert into public.discovery_cards(user_id,display_name,photo_paths) values (${other},'Test',array['1.jpg']);
        create table public.calls(x uuid);
        create function semantic_private.matching_terms(p uuid) returns jsonb language plpgsql as $$
        begin
          insert into public.calls values (p);
          return '[{"label":"Jazz"}]'::jsonb;
        end; $$;
        ${part(migration("0126"), "create or replace function private.may_see_match", "comment on function private.may_see_match")}
        ${part(cache, "create table semantic_private.matching_terms_generations", "-- **Guarded")}
        ${part(cache, "create or replace function semantic_private.cached_matching_terms", "revoke all on function semantic_private.cached_matching_terms")}
        ${part(migration("0466"), "CREATE FUNCTION public.match_card", "-- Both revocations")}
    `);
    await db.exec(migration("0537"));
    await db.exec(migration("0537"));
    for (const rpc of ["match_card", "match_caption_terms"]) {
        const [row] = await query(`select has_function_privilege('anon','public.${rpc}(uuid)','EXECUTE') as anon,
            has_function_privilege('authenticated','public.${rpc}(uuid)','EXECUTE') as signed_in`);
        assert.deepEqual(row, {anon: false,signed_in: true});
    }
    assert.deepEqual(await read(), []);
    assert.deepEqual(await fill(), []);
    await db.exec(`insert into public.conversations values (${me},${other}); set role authenticated`);
    const cold = [{terms: null, photo_paths: ["1.jpg"]}];
    assert.deepEqual(await read(), cold);
    await db.exec("reset role");
    assert.equal(await builds(), 0);
    await db.exec("insert into public.blocks values (true)");
    assert.deepEqual(await fill(), []);
    assert.deepEqual(await read(), []);
    assert.equal(await builds(), 0);
    await db.exec("delete from public.blocks; set role authenticated");
    const fresh = [{terms:[{label:"Jazz"}]}];
    assert.deepEqual(await fill(), fresh);
    assert.deepEqual((await read())[0].terms, fresh[0].terms);
    assert.deepEqual(await fill(), fresh);
    await db.exec("reset role");
    assert.equal(await builds(), 1);
    // Populate a pre-policy cache with duplicates, a specific genre and an
    // identically named work. A revision changes the projection, never the cache.
    const legacy = [
        {kind:"genre", hub:"hub:music", category:"genre", label:"Pop", score:2, block:"genre:pop"},
        {kind:"genre", hub:"hub:music", category:"genre", label:"pop", score:1},
        {kind:"genre", hub:"hub:music", category:"genre", label:"Soundtrack", score:3},
        {kind:"genre", hub:"hub:music", category:"genre", label:"K-pop", score:1},
        {kind:"work", hub:"hub:music", category:"other", label:"Pop", score:1, block:"genre:pop"}
    ];
    await db.query("update semantic_private.matching_terms_cache set terms=$1::jsonb", [JSON.stringify(legacy)]);
    await db.exec(`
        alter table public.conversations add column theme text, add column theme_kind text,
          add column subject_a text, add column subject_b text, add column pronoun_a text, add column pronoun_b text;
        create table public.users(id uuid primary key, sex text);
        create table public.health_sports(user_id uuid,sport text,sessions int,distilled_at timestamptz);
        create table public.distilled_records(user_id uuid,source text,data_type text,item_id text,
          creator text,extra jsonb,removed_at timestamptz,distilled_at timestamptz);
        ${part(migration("0040"), "create or replace function public.seed_icebreaker()", "comment on function public.seed_icebreaker")}
        create trigger conversations_seed_icebreaker before insert on public.conversations
          for each row execute function public.seed_icebreaker();
    `);
    await db.exec(migration("0163"));
    await db.exec(migration("0538"));
    await db.exec(migration("0539"));
    await db.exec(migration("0539"));
    assert.deepEqual((await read())[0].terms, [
        legacy[3], {kind:"work",hub:"hub:music",category:"other",label:"Pop",score:1},
        {kind:"context_only",category:"other",label:"Other",score:5}
    ]);
    assert.deepEqual((await query("select terms from semantic_private.matching_terms_cache"))[0].terms, legacy);
    assert.equal(await builds(), 1);
    const [scopes] = await query(`select
        semantic_private.term_eligible('musicGenre', E' ＰＯＰ \\t Music ') as pop,
        semantic_private.term_eligible('musicGenre', 'SOUNDTRACKS') as ost,
        semantic_private.term_eligible('musicGenre', 'J-pop') as subgenre,
        semantic_private.term_eligible('workGenre', 'Pop') as other,
        has_function_privilege('authenticated', 'semantic_private.term_eligible(text,text)', 'EXECUTE') as exposed`);
    assert.deepEqual(scopes, {pop:false,ost:false,subgenre:true,other:true,exposed:false});
    await db.exec(`insert into public.distilled_records
        select id,'apple_music','song',n::text,'Artist-'||id::text,
        jsonb_build_object('genres',case when n=1 then 'Mandopop|Pop' else 'Pop|Soundtrack' end),
        null,now() from auth.users cross join generate_series(1,4) n`);
    const opener = () => query(`insert into public.conversations(user_a,user_b) values (${me},${other})
                               returning theme,theme_kind`);
    assert.deepEqual(await opener(), [{theme:"Mandopop",theme_kind:"music_genre"}]);
    await db.exec("delete from public.distilled_records where item_id='1'");
    assert.deepEqual(await opener(), [{theme:null,theme_kind:null}]);
    await db.exec("update public.distilled_records set creator='Pop'");
    assert.deepEqual(await opener(), [{theme:"Pop",theme_kind:"artist"}]);
    // New revisions are append-only. Exercise the latest registry too.
    const revisions = readdirSync(dir).filter(path => /^\d+_reviewed_terms_v\d+\.sql$/.test(path)).sort();
    for (const file of revisions.slice(1)) await db.exec(readFileSync(dir + file, "utf8"));
    const registry = JSON.parse(readFileSync(new URL("../semantic/src/written_ontology/term_policy.json",import.meta.url)));
    for (const {scope,label,aliases} of registry.exclusions) {
        for (const value of [label,...aliases]) {
            const result = await db.query("select semantic_private.term_eligible($1,$2) as ok",[scope,value]);
            assert.equal(result.rows[0].ok, false);
        }
    }
    console.log("PASS: reviewed terms, original cache weights, exact matches, icebreaker fallback and privileges");
    await db.exec("update semantic_private.matching_terms_generations set generation=generation+1");
    assert.deepEqual(await read(), cold);
    assert.equal(await builds(), 1);
    await fill();
    assert.equal(await builds(), 2);
    await db.exec("update semantic_private.matching_terms_cache set terms='[]'");
    assert.deepEqual((await read())[0].terms, []);
    await db.exec("update semantic_private.matching_terms_cache set computed_at=now()-interval '25 hours'");
    assert.deepEqual(await read(), cold);
    await db.exec("delete from public.conversations");
    assert.deepEqual(await fill(), []);
    await db.exec(`insert into public.likes values (${other},${me},'pending')`);
    assert.deepEqual(await read(), cold);
    await db.exec("update public.likes set status='declined'");
    assert.deepEqual(await read(), []);
    await db.exec("update public.likes set status='accepted'; delete from public.discovery_cards");
    assert.deepEqual(await read(), []);
    assert.deepEqual(await fill(), []);
    assert.equal(await builds(), 2);
    console.log("PASS: match checks, warm, cold, empty, invalidation, expiration, withdrawal and permissions");
} finally {
    await db.close();
}
