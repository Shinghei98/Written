begin;

-- A former collaborator can still erase copies already saved in their folder.
create policy "library photos removable by their owner" on storage.objects
    for delete to authenticated using (
        bucket_id = 'library-photos'
        and auth.uid()::text = (storage.foldername(name))[1]
    );

commit;
