-- Local raw archives stay available for replay and are visible only to their owners.
begin;

do $$
begin
    if exists (select from cron.job where jobname = 'youtube-raw-archive-retention')
       or to_regprocedure('public.sweep_youtube_raw_archives()') is not null then
        raise exception 'The YouTube raw archive sweep is still installed';
    end if;
    if not exists (select from cron.job where jobname = 'youtube-retention') then
        raise exception 'The separate YouTube distilled data sweep is missing';
    end if;
    if to_regprocedure('api.forget_raw_archives()') is not null then
        raise exception 'The metadata-only erasure function is still installed';
    end if;
end;
$$;

insert into storage.objects (bucket_id, name, owner_id, created_at)
values
    ('raw-source-archives', '00000000-0000-4000-8000-00000000a11c/youtube__videos__1600000000125.json.gz',
     '00000000-0000-4000-8000-00000000a11c', now() - interval '90 days'),
    ('raw-source-archives', '00000000-0000-4000-8000-00000000a11c/apple_music__songs__1600000000125.json.gz',
     '00000000-0000-4000-8000-00000000a11c', now() - interval '90 days'),
    ('raw-source-archives', '00000000-0000-4000-8000-00000000b0b0/youtube__videos__1600000000125.json.gz',
     '00000000-0000-4000-8000-00000000b0b0', now() - interval '90 days');

set local role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-4000-8000-00000000a11c', true);

do $$
begin
    if (select count(*) from storage.objects where bucket_id = 'raw-source-archives') <> 2 then
        raise exception 'The owner should see only their own raw archives';
    end if;
    if not exists (
        select from storage.objects
         where bucket_id = 'raw-source-archives'
           and name = '00000000-0000-4000-8000-00000000a11c/youtube__videos__1600000000125.json.gz'
    ) then
        raise exception 'The older YouTube archive is missing';
    end if;
    if exists (
        select from storage.objects
         where bucket_id = 'raw-source-archives'
           and split_part(name, '/', 1) <> '00000000-0000-4000-8000-00000000a11c'
    ) then
        raise exception 'A different account was visible through archive RLS';
    end if;
end;
$$;

reset role;
rollback;
