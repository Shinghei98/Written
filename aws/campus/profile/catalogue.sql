-- Only the already-published public directory. Same two statements as
-- personality_worker.published_names. The profile role cannot query raw terms.
begin;
create function private.campus_profile_directory(p_ticket uuid) returns jsonb
language plpgsql stable strict security definer set search_path='' as $$
declare
    labels jsonb;
    identities jsonb;
begin
    if not private.campus_profile_current(p_ticket) then return null; end if;
    select coalesce(jsonb_agg(jsonb_build_array(family,concept,english,original,preferred,kind)),'[]')
      into labels from (
            select distinct t.family, t.promoted_concept_id::text, t.english_label,
                   t.original_label, r.preferred_label, r.concept_kind
              from semantic_private.presumed_terms t
              join ontology.concepts c on c.id = t.promoted_concept_id and c.retired_at is null
              join ontology.concept_revisions r on r.concept_id=c.id and r.status='active'
              join ontology.versions v on v.id=r.ontology_version_id and v.status='published'
             where t.canonical_term_id is null and t.excluded_reason is null
               and t.english_label is not null
    ) names(family,concept,english,original,preferred,kind);
    select coalesce(jsonb_agg(jsonb_build_array(family,concept,music,labels_array)),'[]')
      into identities from (
            with recursive active as (
                select r.concept_id,r.ontology_version_id,r.concept_kind,r.preferred_label,c.concept_key
                  from ontology.concept_revisions r
                  join ontology.concepts c on c.id=r.concept_id and c.retired_at is null
                  join ontology.versions v on v.id=r.ontology_version_id and v.status='published'
                 where r.status='active'
            ), terms as (
                select t.id,t.promoted_concept_id,t.family,t.person_subtype from semantic_private.presumed_terms t
                  join active a on a.concept_id=t.promoted_concept_id
                 where t.canonical_term_id is null and t.excluded_reason is null
            ), edges as (
                select e.subject_concept_id as subject,e.object_concept_id as object,e.predicate_key
                  from ontology.concept_edges e
                  join active s on s.concept_id=e.subject_concept_id and s.ontology_version_id=e.ontology_version_id
                  join active o on o.concept_id=e.object_concept_id
                 where e.status='active' and e.predicate_key in ('broader','member_of_group','performed_by','composed_by')
            ), anchors(id,music) as (
                select concept_id,concept_key='hub:music' from active where concept_kind='hub'
                union select object,true from edges where predicate_key='composed_by'
                union select promoted_concept_id,true from terms
                       where family in ('album','music_work','music_recording') or person_subtype='composer'
                union select t.promoted_concept_id,true from terms t
                       join semantic_private.person_category_support s on s.term_id=t.id
                       where s.category='composer' and s.support>0
            ), links(child,parent) as (
                select subject,object from edges where predicate_key in ('broader','member_of_group')
                union select object,subject from edges where predicate_key='performed_by'
            ), ancestry(id,music) as (
                select id,music from anchors
                union select l.child,a.music from ancestry a join links l on l.parent=a.id
            ), roles as (
                select id,bool_or(music) as music from ancestry group by id
            )
            select coalesce(t.family,'creator'),a.concept_id::text,r.music,
                   array_prepend(a.preferred_label,array(
                      select l.label from ontology.concept_labels l
                       where l.concept_id=a.concept_id and l.ontology_version_id=a.ontology_version_id
                         and l.status='active'))
              from active a left join roles r on r.id=a.concept_id
              left join (select distinct promoted_concept_id,family from terms where family in ('person','group')) t
                on t.promoted_concept_id=a.concept_id
             where a.concept_kind='creator'
    ) people(family,concept,music,labels_array);
    return jsonb_build_object('rows',labels,'identities',identities);
end $$;
revoke all on function private.campus_profile_directory(uuid) from public,anon,authenticated,service_role;
grant execute on function private.campus_profile_directory(uuid) to written_profile_worker;
commit;
