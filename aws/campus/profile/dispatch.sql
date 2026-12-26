-- Install after profile.sql, outside automatic pilot migrations. A trusted
-- operator must admit a specific pipeline and a finite window. No token or
-- customer data goes to a client. Even a valid token cannot select a user.
begin;
set local lock_timeout='3s';
create table private.campus_profile_dispatch (
    singleton boolean primary key default true check(singleton),
    token_sha bytea not null check(octet_length(token_sha)=32),
    pipeline text not null check(pipeline in ('campus-v1','campus-us-sol61')),
    enabled_until timestamptz not null,
    remaining integer not null check(remaining between 0 and 1000),
    last_tick timestamptz, last_signal timestamptz
);
alter table private.campus_profile_dispatch enable row level security;
revoke all on private.campus_profile_dispatch from public,anon,authenticated,service_role,written_profile_worker;

create function public.written_profile_dispatch(p_token text)
returns boolean language plpgsql volatile security definer set search_path='' as $$
declare cfg private.campus_profile_dispatch;
        t timestamptz := clock_timestamp();
begin
    if p_token is null or octet_length(p_token)<>64 or p_token !~ '^[a-f0-9]{64}$'
        then raise exception 'Dispatch denied' using errcode='42501'; end if;
    update private.campus_profile_dispatch set last_tick=t
     where singleton and token_sha=sha256(convert_to(p_token,'UTF8'))
     returning * into cfg;
    if not found then raise exception 'Dispatch denied' using errcode='42501'; end if;
    if cfg.enabled_until<=t then return false; end if;
    -- No recorded provider submission means a lost lease can be reclaimed.
    -- A submitted step needs reconciliation before any further attempt.
    update private.campus_profile_runs r
       set state=case when r.calls=0 and private.campus_profile_eligible(r)
                      then 'queued' else 'held' end,
           expires=null,ticket=null,pinned=null
     where r.pipeline=cfg.pipeline and r.state='running' and r.expires<=t;
    if cfg.remaining=0 or cfg.last_signal>t-interval '45 seconds' then return false; end if;
    if not exists(select from private.campus_profile_runs r
         where r.pipeline=cfg.pipeline and r.state='queued' and r.calls=0
           and private.campus_profile_eligible(r))
        then return false; end if;
    update private.campus_profile_dispatch
       set remaining=remaining-1,last_signal=t where singleton;
    return true;
end $$;
revoke all on function public.written_profile_dispatch(text) from public,anon,authenticated,service_role;
grant execute on function public.written_profile_dispatch(text) to anon;
notify pgrst,'reload schema';
commit;
