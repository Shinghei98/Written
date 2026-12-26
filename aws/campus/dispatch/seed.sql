-- Single-use synthetic GoTrue fixtures on the isolated replay database only.
-- The operator consumes returned passwords in memory. Never print or commit them.
do $$ begin
 if to_regclass('written_phone.review_receipts') is null or exists(select from auth.users)
    or exists(select from storage.objects) or to_regclass('private.personality_jobs') is not null
 then raise exception 'Expected unused Written staging'; end if;
end $$;
create table written_phone.broker(
    user_id uuid primary key references auth.users(id) on delete cascade,
    expires_at timestamptz not null);
alter table written_phone.broker enable row level security;
revoke all on written_phone.broker from public,anon,authenticated,service_role;
-- The broker signs in like any other test user and has no administrative key.
-- Limit its reads to the one participant's live lease and matching archive.
create function public.written_test_pet_archive_path(p_ticket uuid,p_file text)
returns text language sql stable security definer set search_path='' as $$
 select public.pet_archive_path(p_ticket,p_file)
 where exists(select from written_phone.broker where user_id=auth.uid() and expires_at>now())
$$;
create function public.written_test_pet_file(p_name text)
returns boolean language sql stable security definer set search_path='' as $$
 select exists(select from written_phone.broker b join written_phone.pet_art a
    on a.ticket is not null and a.expires_at>now()
    where b.user_id=auth.uid() and b.expires_at>now()
      and public.pet_archive_path(a.ticket,split_part(p_name,'/',2))=p_name)
$$;
revoke all on function public.written_test_pet_archive_path(uuid,text),public.written_test_pet_file(text)
    from public,anon,authenticated,service_role;
grant execute on function public.written_test_pet_archive_path(uuid,text),public.written_test_pet_file(text)
    to authenticated;
create policy written_phone_lease on storage.objects for select to authenticated
   using(bucket_id='raw-source-archives' and public.written_test_pet_file(name));

-- No email, SMS or invite is sent. The clients still perform real password
-- sign-in and /user verification through hosted Supabase Auth.
create temporary table fixture_inputs on commit drop as
select kind,gen_random_uuid() as id,gen_random_uuid() as reply,
       'replay-'||kind||'-'||gen_random_uuid()::text||'@example.com' as email,
       replace(gen_random_uuid()::text||gen_random_uuid()::text,'-','') as pw
from (values('owner'),('other'),('broker')) a(kind);
insert into auth.users(instance_id,id,aud,role,email,encrypted_password,email_confirmed_at,
    confirmation_token,recovery_token,email_change_token_new,email_change,email_change_token_current,
    phone_change,phone_change_token,reauthentication_token,raw_app_meta_data,raw_user_meta_data,created_at,updated_at)
select '00000000-0000-0000-0000-000000000000',id,'authenticated','authenticated',email,
       extensions.crypt(pw,extensions.gen_salt('bf',10)),now(),'','','','','','','','',
       '{"provider":"email","providers":["email"],"written_test":"phone-v1"}','{}',now(),now()
from fixture_inputs;
insert into auth.identities(user_id,provider_id,identity_data,provider,created_at,updated_at)
select id,id::text,jsonb_build_object('sub',id::text,'email',email,'email_verified',true),'email',now(),now()
from fixture_inputs;
insert into written_phone.broker select id,now()+interval '95 minutes' from fixture_inputs where kind='broker';
insert into written_phone.participants select id from fixture_inputs where kind in ('owner','other');
insert into written_phone.source_connections select id,'chewy' from fixture_inputs where kind='owner';
insert into written_phone.summary_distilled_records
select id,'chewy','pet','pet-1','Milo','Cat','Cat · Domestic Shorthair','{}',null from fixture_inputs where kind='owner';
insert into written_phone.personality_claim_reports
select id,reply,'r1','digest1','synthetic-v1','chatgpt',null,null from fixture_inputs where kind='owner';
insert into written_phone.review_receipts select id,reply,'r1','digest1' from fixture_inputs where kind='owner';
notify pgrst,'reload schema';
select * from fixture_inputs order by kind;
