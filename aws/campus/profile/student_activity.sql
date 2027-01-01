-- Apply once inside a transaction on the student overlay after student_inference.
-- Keep the existing RPC, its permissions and the entire ready-deck contract.
-- An unsettled reservation is evidence of a guarded send awaiting a receipt.
-- It cannot establish that the provider received the request.
set local search_path=pg_catalog;
set local lock_timeout='3s';

do $upgrade$
declare
    target constant regprocedure := 'student_api.campus_sol_joint(uuid)'::regprocedure;
    original text := pg_get_functiondef(target);
    prior constant text := $prior$ select * into r from student_private.campus_profile_runs where user_id=auth.uid() and import_id=p_import_id;
 if not found or not coalesce(student_private.campus_profile_current(r.ticket),false)
    or r.sol_deck is null or r.sol_path is not null
    or r.pinned is distinct from student_private.anchor_revision(student_private.campus_profile_payload(r))
 then return '{"state":"unavailable"}'; end if;
 return jsonb_build_object('state','ready','run_id',r.import_id,'revision',r.revision,'deck',r.sol_deck);$prior$;
    replacement constant text := $updated$ select * into r from student_private.campus_profile_runs where user_id=auth.uid() and import_id=p_import_id;
 if not found or not coalesce(student_private.campus_profile_current(r.ticket),false)
    or r.sol_path is not null
 then return '{"state":"unavailable"}'; end if;
 -- Reject idle polls before hashing a potentially large pinned input.
 if r.sol_deck is null and (r.anchor_ids is null or r.pinned is null or not exists(
     select from student_private.inference_usage u
       join student_private.inference_window w using(event_id)
       join student_private.campus_profile_pool p using(event_id)
      where u.lease_hash=sha256(uuid_send(r.ticket)) and u.ordinal=r.calls
        and u.model in ('sol','luna') and u.settled is null
        and not p.paused and p.opens_at=w.opens_at and p.closes_at=w.closes_at
        and w.opens_at<=clock_timestamp() and w.closes_at>clock_timestamp()
 )) then return '{"state":"unavailable"}'; end if;
 if r.pinned is distinct from student_private.anchor_revision(student_private.campus_profile_payload(r))
 then return '{"state":"unavailable"}'; end if;
 if r.sol_deck is null then return '{"state":"unavailable","inferring":true}'; end if;
 return jsonb_build_object('state','ready','run_id',r.import_id,'revision',r.revision,'deck',r.sol_deck);$updated$;
begin
    if cardinality(string_to_array(original,prior)) is distinct from 2
    then raise exception 'Unexpected student joint status definition'; end if;
    execute replace(original,prior,replacement);
    if pg_get_functiondef(target) is distinct from replace(original,prior,replacement)
    then raise exception 'Unexpected student joint status installation'; end if;
end $upgrade$;
