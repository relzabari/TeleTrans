-- Only the server-side service role may manage Reader grants.
grant insert, delete on public.reader_members to service_role;
