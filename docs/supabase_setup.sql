-- Run once in the Supabase SQL editor (project can be shared with other apps; these are separate tables).
create table if not exists kv_store (
  key text primary key,
  value jsonb not null,
  updated_at timestamptz default now()
);

create table if not exists signal_log (
  run_date date not null,
  list_name text not null,          -- momentum | meanrev | meanrev_full
  symbol text not null,
  entry_price numeric,
  rank int,
  extra jsonb,
  created_at timestamptz default now(),
  primary key (run_date, list_name, symbol)
);

-- The app uses the service-role key from the server only. Keep row level security ON so the public anon key cannot read these tables.
alter table kv_store enable row level security;
alter table signal_log enable row level security;
