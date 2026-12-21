create table if not exists public.message_archive (
    source_chat_id bigint not null,
    source_message_id bigint not null,
    sent_at timestamptz,
    reply_to_message_id bigint,
    media_type text,
    original_text text not null,
    translated_text text,
    translation_status text not null
        check (translation_status in ('translated', 'failed', 'not_applicable')),
    matched_keywords text[] not null default '{}',
    first_saved_at timestamptz not null default now(),
    primary key (source_chat_id, source_message_id)
);

create index if not exists message_archive_channel_time_idx
    on public.message_archive (source_chat_id, sent_at desc, source_message_id desc);

alter table public.message_archive enable row level security;
revoke all on public.message_archive from public, anon, authenticated;
grant select, insert, update on public.message_archive to service_role;
