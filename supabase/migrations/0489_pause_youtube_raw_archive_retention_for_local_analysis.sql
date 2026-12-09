-- Local raw replay only. Stop the scheduled raw archive sweep from 0328.
select cron.unschedule(jobid)
  from cron.job
 where jobname = 'youtube-raw-archive-retention';

drop function public.sweep_youtube_raw_archives();

-- The app uses the Storage API for explicit erasure. Retire the old RPC so
-- it cannot remove metadata while leaving the physical object behind.
drop function api.forget_raw_archives();
