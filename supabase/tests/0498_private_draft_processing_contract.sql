-- Synthetic accounts and offers exist only inside this transaction.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    offer uuid := gen_random_uuid();
    connected timestamptz := now();
    notice constant text := 'private-draft-2026-12-16';
begin
    if has_function_privilege('anon','api.private_draft_options()','execute')
       or has_function_privilege('anon','api.choose_private_draft(uuid,timestamptz,int,text,boolean)','execute')
       or has_table_privilege('authenticated','private.draft_processor_offers','insert')
       or has_table_privilege('authenticated','private.draft_processor_choices','select')
       or has_function_privilege('authenticated','private.draft_processor_options(uuid)','execute')
    then raise exception 'Unexpected direct access'; end if;
    insert into auth.users(id,email) values (who,who::text||'@example.invalid'), (other,other::text||'@example.invalid');
    insert into public.source_connections(user_id,source,connected_at) values (who,'google_calendar',connected);
    if exists (select from private.draft_processor_options(who) where allowed)
    then raise exception 'A connection became a grant'; end if;
    insert into private.draft_processor_offers(id,source,processor,notice,retention_hours,review_reference,expires_at)
        values (offer,'google_calendar','openai',notice,0,'rollback test',now()+interval '1 hour');
    perform set_config('request.jwt.claim.sub',who::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',who,'role','authenticated')::text,true);
    set local role authenticated;
    if not exists(select from api.private_draft_options() where offer_id=offer and allowed is null)
    then raise exception 'Available is not consent'; end if;
    begin
        perform api.choose_private_draft(offer,connected,0,'outdated',true);
        raise exception 'Old notice accepted' using errcode='XX000';
    exception when raise_exception then null; end;
    begin
        perform api.choose_private_draft(offer,connected,1,notice,true);
        raise exception 'Wrong retention accepted' using errcode='XX000';
    exception when raise_exception then null; end;
    perform api.choose_private_draft(offer,connected,0,notice,true);
    if not exists(select from api.private_draft_options() where allowed)
    then raise exception 'Missing explicit choice'; end if;
    perform api.choose_private_draft(offer,connected,0,notice,false);
    if exists(select from api.private_draft_options() where allowed)
    then raise exception 'Withdrawal failed'; end if;
    perform api.choose_private_draft(offer,connected,0,notice,true);
    perform set_config('request.jwt.claim.sub',other::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',other,'role','authenticated')::text,true);
    if exists(select from api.private_draft_options()) then raise exception 'Wrong account'; end if;
    begin
        perform api.choose_private_draft(offer,connected,0,notice,true);
        raise exception 'Unconnected account accepted' using errcode='XX000';
    exception when raise_exception then null; end;
    reset role;
    delete from public.source_connections where user_id=who and source='google_calendar';
    if exists(select from private.draft_processor_choices where user_id=who)
    then raise exception 'Choice survived disconnect'; end if;
end;
$test$;
rollback;
