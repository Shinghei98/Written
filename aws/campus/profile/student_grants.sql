-- Fresh isolated student installation only, after the 0551 schema.
-- Preserve RLS and the column restrictions in 0009, 0018 and 0033.
begin;
do $student_rest$
declare rel regclass;
begin
    foreach rel in array array[
        'public.users'::regclass, 'public.source_connections'::regclass,
        'public.distilled_records'::regclass, 'public.health_signals'::regclass,
        'public.health_sports'::regclass, 'public.bans'::regclass,
        'public.photos'::regclass, 'public.discovery_cards'::regclass,
        'public.device_tokens'::regclass, 'public.likes'::regclass,
        'public.conversations'::regclass, 'public.messages'::regclass,
        'public.shared_posts'::regclass, 'public.bookmarks'::regclass,
        'public.blocks'::regclass, 'public.reports'::regclass, 'public.remove_list'::regclass
    ] loop
        if not exists(select from pg_class where oid=rel and relrowsecurity)
            or not exists(select from pg_policy where polrelid=rel)
        then raise exception 'Student access requires RLS and policies on %', rel; end if;
    end loop;
    foreach rel in array array[
        'public.summary_distilled_records'::regclass,
        'public.summary_health_signals'::regclass,
        'public.summary_health_sports'::regclass
    ] loop
        if not exists(select from pg_class where oid=rel and relkind='v' and
                      reloptions && array['security_invoker=on','security_invoker=true'])
        then raise exception 'Student restore requires caller permissions on %', rel; end if;
    end loop;
end $student_rest$;

grant usage on schema public to authenticated, service_role;
grant usage on schema api to authenticated;
-- Only the auth triggers populate the phone. A profile upsert includes id.
revoke insert, update on public.users from public, anon, authenticated;
grant select, delete on public.users to authenticated;
grant insert (id, first_name, last_name, photos_added_at, birth_date, birth_year, sex,
              place, tree_seed, has_explored, interested_in, flirt_level, response_time),
      update (id, first_name, last_name, photos_added_at, birth_date, birth_year, sex,
              place, tree_seed, has_explored, interested_in, flirt_level, response_time)
      on public.users to authenticated;
-- The base import and invoker grants already ran after 0044. PostgREST
-- merge-duplicates sets both primary key columns in the upsert statement.
grant update (user_id, source) on public.source_connections to authenticated;
grant select on public.summary_health_signals, public.summary_health_sports to authenticated;
grant select, insert, update on public.bans to authenticated;
revoke execute on function public.append_source_records(text,jsonb) from public, anon;
grant execute on function public.append_source_records(text,jsonb) to authenticated;

grant select, insert, update, delete on public.photos, public.discovery_cards,
    public.device_tokens to authenticated;
grant select, insert on public.shared_posts, public.likes, public.conversations,
    public.messages, public.remove_list to authenticated;
grant insert on public.reports to authenticated;
grant select, insert, delete on public.bookmarks, public.blocks to authenticated;
-- 0009 and 0018 already grant the narrow updates for messages and likes.

-- Edge functions use the project service role only on the server. Column
-- reads include the fields used in PostgREST filters and ordering.
grant select (id,phone) on public.users to service_role;
grant select (user_id) on public.distilled_records to service_role;
grant select (id,user_a,user_b) on public.conversations to service_role;
grant select (user_id,position,object_path) on public.photos to service_role;
grant select (user_id,token,environment), delete on public.device_tokens to service_role;
commit;
