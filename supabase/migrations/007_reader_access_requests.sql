create table if not exists public.reader_access_requests (
    id uuid primary key default gen_random_uuid(),
    email text not null unique,
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'approved', 'rejected', 'review')),
    created_at timestamptz not null default now(),
    check (char_length(email) between 3 and 254)
);

alter table public.reader_access_requests enable row level security;
revoke all on public.reader_access_requests from public, anon, authenticated;
grant select, insert, update on public.reader_access_requests to service_role;
