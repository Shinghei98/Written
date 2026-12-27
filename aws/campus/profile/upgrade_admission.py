"""Print the closed 7e admission patch for 8f6db03. Never connect or apply it."""
from hashlib import sha256
from pathlib import Path


def render():
    # pg_get_functiondef pins the complete installed definitions, including
    # signatures and security settings. A different deparser must be reviewed.
    source = Path(__file__).with_name("admission.sql").read_text()
    request = source.split("create function api.request_campus_profile(", 1)[1].split("as $$", 1)[1].split("$$;", 1)[0]
    if sha256(request.encode()).hexdigest() != "798bdf3c45de2ab8afdbf2bcd293b840ee9314f4b4a86bc06480976a8a51459c":
        raise ValueError("Review the revised admission function first")
    readiness = Path(__file__).with_name("closed_readiness.sql").read_text().strip().removesuffix(";")
    return f"""begin;
set local lock_timeout='3s';
set local statement_timeout='30s';
set local search_path=pg_catalog;
lock table private.campus_profile_routes, private.campus_profile_runs,
           private.campus_profile_consent, private.campus_profile_dispatch,
           private.campus_profile_budget, private.sticker_dispatch_config,
           private.pet_art_service, private.pet_art, private.origin_art in share row exclusive mode;
do $upgrade$
declare
    checks jsonb;
    target regprocedure;
    expected text;
    original text;
    old_source text;
    revised text;
    owner_id oid;
    grants aclitem[];
begin
    select to_jsonb(q) into strict checks from (
{readiness}
    ) q;
    if (select count(*) from jsonb_each(checks) where value='true'::jsonb)<>10
       or exists(select from jsonb_each(checks) where value is distinct from 'true'::jsonb)
    then raise exception 'Expected the fully closed pilot'; end if;

    -- Verify that 0544 still defines eligibility through the same reply helper.
    if encode(sha256(convert_to(pg_get_functiondef(
           'private.active_personality_input(uuid,uuid)'::regprocedure),'UTF8')),'hex')
           is distinct from 'fe4dbde8d04519bd85c46c6ce80ef26cb62402e9bf769803d20e4e01e26070d4'
       or encode(sha256(convert_to(pg_get_functiondef(
           'private.active_personality_reply(uuid,uuid)'::regprocedure),'UTF8')),'hex')
           is distinct from 'cd51d232dbffebbfc070c120a73670e1d49ddf69ffb36ba526f1949931f166d4'
    then raise exception 'Unexpected personality eligibility helpers'; end if;

    for target,expected in values
        ('api.request_campus_profile(uuid,jsonb,text[],text)'::regprocedure,
         '7a30bd8ac3351805e6998d309527508ecec4a03081859c5936d04c061f2aa3b1'),
        ('api.revoke_campus_profile(uuid)'::regprocedure,
         'ab10d9a81a2426b1063c149fd6d1705f3fe8122459b5f1ea58656d639e3a8600')
    loop
        select pg_get_functiondef(p.oid),p.prosrc,p.proowner,p.proacl
          into strict original,old_source,owner_id,grants
          from pg_proc p where p.oid=target;
        if encode(sha256(convert_to(original,'UTF8')),'hex') is distinct from expected
           or owner_id<>'postgres'::regrole or grants is null
           or exists(select from aclexplode(grants) where grantee not in (owner_id,'authenticated'::regrole)
                       or is_grantable)
        then raise exception 'Unexpected installed function or access for %',target; end if;
        if target='api.request_campus_profile(uuid,jsonb,text[],text)'::regprocedure then
            revised:=replace(original,old_source,$reviewed${request}$reviewed$);
        else
            revised:=replace(original,'private.active_personality_input(me,p_import_id)',
                                      'private.active_personality_reply(me,p_import_id)');
        end if;
        if revised=original then raise exception 'Missing eligibility check for %',target; end if;
        execute revised;
        if not exists(select from pg_proc p where p.oid=target and p.proowner=owner_id
                      and p.proacl=grants and pg_get_functiondef(p.oid)=revised)
        then raise exception 'Admission definition or access changed for %',target; end if;
    end loop;
end $upgrade$;
commit;"""


if __name__ == "__main__":
    print(render())
