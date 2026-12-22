create table if not exists public.reader_members (
    user_id uuid primary key references auth.users(id) on delete cascade
);

alter table public.reader_members enable row level security;
revoke all on public.reader_members from public, anon, authenticated;
grant select on public.reader_members to service_role;
