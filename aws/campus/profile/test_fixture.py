"""Build a disposable offline profile test database, never a pilot migration."""
from uuid import UUID

from aws.campus.artflow.check import MIGRATIONS, bootstrap
import campus_profile
from prepare_internal_recall import IMPORT_SCHEMA
from written_ontology.sol_pipeline import _json


def _part(number, start, end):
    path, = MIGRATIONS.glob(f"{number:04}_*.sql")
    sql = path.read_text()
    index = sql.index(start)
    return sql[index:sql.index(end, index)]


def bootstrap_sql():
    """Extend the hosted-art rehearsal with the real ordered deck and evidence writers."""
    statements = []
    for sql in bootstrap():
        if not sql.lstrip().startswith("create table private.personality_questions("):
            statements.append(sql)
            continue
        # Replace the art-only placeholders before any review functions bind their types.
        statements.extend([
            _part(501, "create table private.personality_questions", "-- Check freshness"),
            _part(502, "alter table private.personality_questions", "-- The Realtime"),
            _part(506, "alter table private.personality_questions", "-- Keep all three"),
            _part(507, "alter table private.personality_questions", "create or replace function private.replace_"),
            _part(508, "alter table private.personality_questions", "create or replace function private.replace_"),
            _part(510, "create table if not exists private.personality_card_policies", "-- A reviewed empty"),
            _part(516, "alter table private.personality_card_policies", "alter table private.personality_staged"),
            _part(524, "alter table private.personality_card_policies", "-- Use the same full-snapshot"),
            _part(524, "create or replace function private.clear_personality_questions", "-- One gate"),
            _part(524, "create or replace function private.replace_personality_questions", "-- Keep the 0509"),
            next(MIGRATIONS.glob("0528_*.sql")).read_text(),
            _part(533, "alter table private.personality_questions", "create or replace function private.record_"),
            "alter table private.personality_claims add column memory_lists jsonb,add column evidence_score smallint;",
        ])
    return "\n".join(statements)


def consent_bytes(owner: str):
    return _json(dict(owner_id=str(UUID(str(owner))), build="77", schema=IMPORT_SCHEMA,
                      purpose="private_profile_evaluation")).encode()


def seed_sql(owner: str, import_id: str):
    """Enqueue through the signed-in request RPC using the same deterministic synthetic import."""
    owner, import_id = str(UUID(str(owner))), str(UUID(str(import_id)))
    rows = campus_profile.records(owner, import_id)
    rows.append(dict(user_id=owner, source="chewy", data_type="pet", item_id="pet-1", name="PrivateName",
                     creator="Dog", detail="Dog · Corgi", extra={"color": "Red"}))
    records = _json(rows).replace("'", "''")
    return f"""
        begin;
        select set_config('request.jwt.claim.sub','{owner}',true);
        insert into auth.users(id,email) values ('{owner}','{owner}@example.invalid');
        insert into public.source_connections(user_id,source,record_count,last_distilled_at)
            select '{owner}',source,1,now() from unnest(array['amazon','chatgpt','chewy']) s(source);
        insert into storage.objects(bucket_id,name,owner_id,version,metadata)
            values ('library-photos',private.import_storage_root('{owner}')||'/internal-import.json',
                    '{owner}','1',jsonb_build_object('size',{len(consent_bytes(owner))}));
        insert into public.distilled_records
            (user_id,source,data_type,item_id,name,creator,detail,extra,collected_at)
            select user_id,source,data_type,item_id,name,creator,detail,extra,now()
              from jsonb_to_recordset('{records}'::jsonb)
                r(user_id uuid,source text,data_type text,item_id text,name text,creator text,detail text,extra jsonb);
        set constraints all immediate;
        set local role authenticated;
        do $$ begin
            if api.request_personality_analysis('{import_id}') is not true then
                raise exception 'Synthetic profile request failed';
            end if;
        end $$;
        commit;
    """
