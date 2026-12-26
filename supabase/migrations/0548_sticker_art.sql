-- Private pet artwork is explicitly requested from an eligible notebook.
-- No profile data, shared cache, artwork ticket or owner ID comes from the phone.
begin;
set local lock_timeout = '3s';

create table if not exists private.pet_art (
    user_id uuid primary key references private.personality_claim_reports(user_id) on delete cascade,
    import_id uuid not null,
    scope text not null,
    consent_at timestamptz not null default clock_timestamp(),
    consent_version text not null default 'pet-v1' check(consent_version='pet-v1'),
    ticket uuid unique,
    expires_at timestamptz,
    attempts smallint not null default 0 check (attempts between 0 and 3),
    due_at timestamptz not null default clock_timestamp(),
    outcome text check (outcome in ('portrait','description','unavailable','failed','removed')),
    png bytea,
    check ((ticket is null)=(expires_at is null)),
    check (ticket is null or outcome is null),
    check ((png is not null)=coalesce(outcome in ('portrait','description'),false)),
    check (png is null or (
        octet_length(png) between 67 and 1048576 and
        substring(png from 1 for 29)=decode('89504e470d0a1a0a0000000d4948445200000200000002000806000000','hex') and
        position(decode('49444154','hex') in png)>33 and
        substring(png from octet_length(png)-11)=decode('0000000049454e44ae426082','hex')))
);
create index if not exists pet_art_due on private.pet_art(due_at) where outcome is null;
-- A worker advertises availability only after its configuration check.
create table if not exists private.pet_art_service (
    id boolean primary key default true check(id),
    until_at timestamptz not null
);
alter table private.pet_art enable row level security;
alter table private.pet_art_service enable row level security;
revoke all on private.pet_art, private.pet_art_service from public,anon,authenticated,service_role;

-- Latest complete capture per connected retailer, confined to the active
-- storage generation. The worker verifies the CSV row and SHA-256 of each
-- referenced page before passing an individual portrait to the artist.
create or replace function private.pet_art_input(p_owner uuid,p_import uuid)
returns table(scope text, profiles jsonb)
language sql stable strict security invoker set search_path = '' as $$
    with captures as materialized (
        select c.source,
               m.name as manifest, m.version
          from public.source_connections c
          left join lateral (
              select o.name,o.version from storage.objects o
               where o.bucket_id='raw-source-archives' and o.owner_id=p_owner::text
                 and o.name like private.import_storage_root(p_owner)||'/'||c.source||'%'
                 and o.name ~ ('^'||private.import_storage_root(p_owner)||'/'||c.source||
                     '_orders__[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}__manifest[.]json[.]gz$')
               order by o.updated_at desc, o.name desc limit 1
          ) m on true
         where c.user_id=p_owner and c.source in ('chewy','petsmart')
    ), pets as materialized (
        select jsonb_agg(jsonb_build_object(
            'source',d.source,'item_id',d.item_id,'name',d.name,'creator',coalesce(d.creator,''),
            'detail',coalesce(d.detail,''),'color',coalesce(d.extra->>'color',''),
            'manifest',split_part(c.manifest,'/',-1))
            order by d.source collate "C", d.item_id collate "C") as rows
          from public.summary_distilled_records d join captures c using (source)
         where d.user_id=p_owner and d.data_type='pet' and d.removed_at is null
           and length(btrim(d.name)) between 1 and 160 and length(d.item_id) between 1 and 256
           and (c.manifest is not null
                or (nullif(btrim(d.detail),'') is not null and d.detail is distinct from d.creator)
                or (nullif(btrim(d.creator),'') is not null and nullif(btrim(d.extra->>'color'),'') is not null))
    )
    select encode(sha256(convert_to(jsonb_build_array('pet-v1',p_owner,p_import,
                private.import_storage_root(p_owner),r.revision,r.prediction_sha256,p.rows,
                (select jsonb_agg(jsonb_build_array(source,version) order by source) from captures))::text,
                'UTF8')),'hex'), p.rows
      from pets p join private.personality_claim_reports r
        on r.user_id=p_owner and r.import_id=p_import
      cross join lateral private.personality_review_scope(p_owner,p_import) s
     where p.rows is not null and (r.revision,r.prediction_sha256)=(s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection()
$$;
revoke all on function private.pet_art_input(uuid,uuid) from public,anon,authenticated,service_role;

-- A disconnect invalidates the complete choice, even if another retailer remains.
create or replace function private.forget_pet_art()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
    delete from private.pet_art where user_id=old.user_id;
    return null;
end;
$$;
revoke all on function private.forget_pet_art() from public,anon,authenticated,service_role;
create or replace trigger forget_retail_pet_art after delete on public.source_connections
    for each row when (old.source in ('chewy','petsmart')) execute function private.forget_pet_art();
create or replace trigger forget_replaced_pet_art after update of import_id,revision,prediction_sha256
    on private.personality_claim_reports for each row
    when ((old.import_id,old.revision,old.prediction_sha256) is distinct from
          (new.import_id,new.revision,new.prediction_sha256)) execute function private.forget_pet_art();

create or replace function api.pet_sticker(p_import_id uuid,p_action text default 'status',p_scope text default null)
returns table(payload jsonb) language plpgsql volatile security definer set search_path = '' as $$
declare
    me uuid:=auth.uid();
    current_scope text;
    job private.pet_art%rowtype;
    online boolean:=exists(select from private.pet_art_service where until_at>clock_timestamp());
begin
    if me is null or p_import_id is null then return; end if;
    if p_action not in ('status','request_v1','remove') or p_action is null then
        raise exception 'Invalid sticker operation' using errcode='22023';
    end if;
    if p_action='remove' then
        update private.pet_art set outcome='removed',png=null,ticket=null,expires_at=null
         where user_id=me and import_id=p_import_id and scope=p_scope;
        if not found then return; end if;
        return query select jsonb_build_object('state','removed');
        return;
    end if;
    if not online and not exists(select from private.pet_art a where a.user_id=me and a.import_id=p_import_id)
    then return; end if;
    select i.scope into current_scope from private.pet_art_input(me,p_import_id) i;
    if current_scope is null then return; end if;
    if p_action='request_v1' then
        if p_scope is distinct from current_scope then return; end if;
        if online then
            -- Idempotent replay, including after a lost response. Removing a
            -- design withdraws this grant for the remainder of this input.
            insert into private.pet_art as a(user_id,import_id,scope)
                values(me,p_import_id,current_scope)
            on conflict (user_id) do update set import_id=p_import_id,scope=current_scope,
                consent_at=clock_timestamp(),attempts=0,due_at=clock_timestamp(),
                ticket=null,expires_at=null,outcome=null,png=null
             where a.scope<>current_scope;
        end if;
    end if;
    select * into job from private.pet_art a
     where a.user_id=me and a.import_id=p_import_id and a.scope=current_scope;
    if not found and not online then return; end if;
    return query select jsonb_build_object(
        'scope', current_scope,
        'state',case when job.user_id is null then 'available'
                     when job.png is not null then 'ready'
                     when job.outcome is not null then job.outcome
                     when job.attempts>=3 and job.expires_at<=clock_timestamp() then 'failed'
                     else 'pending' end,
        'basis',case when job.png is not null then job.outcome end,
        'png',replace(encode(job.png,'base64'),E'\n',''));
end;
$$;
revoke all on function api.pet_sticker(uuid,text,text) from public,anon,authenticated,service_role;
grant execute on function api.pet_sticker(uuid,text,text) to authenticated;

-- Give the two dedicated worker logins EXECUTE only on their own private
-- entry points. Credentials and login creation stay outside source control.
create or replace function private.lease_pet_art()
returns table(ticket uuid,profiles jsonb)
language plpgsql volatile security definer set search_path = '' as $$
declare
    candidate private.pet_art%rowtype;
    lease uuid;
    inputs jsonb;
begin
    insert into private.pet_art_service(until_at) values(clock_timestamp()+interval '16 minutes')
        on conflict(id) do update set until_at=excluded.until_at
            where private.pet_art_service.until_at<clock_timestamp()+interval '15 minutes';
    for candidate in select a.* from private.pet_art a
        where a.outcome is null and a.attempts<3 and a.due_at<=clock_timestamp()
        order by a.due_at limit 8 for update skip locked
    loop
        select i.profiles into inputs from private.pet_art_input(candidate.user_id,candidate.import_id) i
         where i.scope=candidate.scope;
        if inputs is null then
            delete from private.pet_art where user_id=candidate.user_id;
            continue;
        end if;
        lease:=gen_random_uuid();
        update private.pet_art set ticket=lease,expires_at=clock_timestamp()+interval '15 minutes',
            attempts=attempts+1, due_at=clock_timestamp()+interval '20 minutes'
         where user_id=candidate.user_id;
        return query select lease,inputs;
        return;
    end loop;
end;
$$;

create or replace function private.pet_ticket_current(p_ticket uuid)
returns boolean language sql stable security definer set search_path = '' as $$
    select exists(select from private.pet_art a
        cross join lateral private.pet_art_input(a.user_id,a.import_id) i
        where a.ticket=p_ticket and a.expires_at>statement_timestamp() and a.scope=i.scope)
$$;

-- A storage broker can fetch only a named page from an active ticket's
-- retailer manifest. The worker never gets the service role or storage root.
create or replace function public.pet_archive_path(p_ticket uuid,p_file text)
returns text language sql stable strict security definer set search_path = '' as $$
    select private.import_storage_root(a.user_id)||'/'||p_file
      from private.pet_art a
      cross join lateral private.pet_art_input(a.user_id,a.import_id) i
     where a.ticket=p_ticket and a.expires_at>statement_timestamp() and a.scope=i.scope
       and p_file ~ '^(chewy|petsmart)_orders__[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}__(manifest|page-[1-9][0-9]{0,5})[.]json[.]gz$'
       and exists(select from jsonb_array_elements(i.profiles) x
                   where x->>'manifest'=regexp_replace(p_file,'page-[0-9]+[.]json[.]gz$','manifest.json.gz'))
       and exists(select from storage.objects o where o.bucket_id='raw-source-archives'
                   and o.owner_id=a.user_id::text and o.name=private.import_storage_root(a.user_id)||'/'||p_file)
$$;
revoke all on function public.pet_archive_path(uuid,text) from public,anon,authenticated,service_role;
grant execute on function public.pet_archive_path(uuid,text) to service_role;

create or replace function private.finish_pet_art(p_ticket uuid,p_result text,p_png bytea)
returns boolean language plpgsql volatile security definer set search_path = '' as $$
begin
    if p_result is null or p_result not in ('portrait','description','unavailable','retry')
       or (p_png is not null)<>(p_result in ('portrait','description')) then
        raise exception 'Invalid sticker result' using errcode='22023';
    end if;
    update private.pet_art a set png=p_png, ticket=null, expires_at=null,
        outcome=case when p_result<>'retry' then p_result when attempts>=3 then 'failed' end,
        due_at=clock_timestamp()+case when attempts=1 then interval '5 minutes' else interval '30 minutes' end
     where a.ticket=p_ticket and a.expires_at>clock_timestamp()
       and (p_result='retry' or private.pet_ticket_current(p_ticket));
    return found;
end;
$$;
revoke all on function private.lease_pet_art(),private.pet_ticket_current(uuid),
    private.finish_pet_art(uuid,text,bytea) from public,anon,authenticated,service_role;

create or replace function private.origin_ticket_current(p_ticket uuid)
returns boolean language sql stable security definer set search_path = '' as $$
    select exists(select from private.origin_art a
        join private.requested_origin_art r on (r.country,r.city_key)=(a.country,a.city_key)
        where a.ticket=p_ticket and a.leased_until>statement_timestamp() and a.style=private.origin_art_style())
$$;
revoke all on function private.origin_ticket_current(uuid) from public,anon,authenticated,service_role;
alter function private.lease_origin_art() security definer;
alter function private.finish_origin_art(uuid,text,bytea) security definer;
alter function private.fail_origin_art(uuid) security definer;

notify pgrst, 'reload schema';
commit;
