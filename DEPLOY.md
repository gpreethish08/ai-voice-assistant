# Deploying Study Buddy to Vercel

Study Buddy is structured for zero-config Vercel deployment:
- Static frontend served from `public/` (`public/index.html`, `public/styles.css`, `public/auth.js`, `public/app.js`, `public/assets/`)
- Stateless FastAPI backend served from `main.py` on `/api/*`
- Function duration configured in `vercel.json` (`maxDuration: 60` for `main.py`)
- Dependencies pinned in `requirements.txt`

---

## 1. Create Supabase Tables & Policies

Run the following SQL in your **Supabase Dashboard → SQL Editor** so per-user chats and serverless rate limiting work cleanly:

```sql
-- Persistent rate limiting table required for Vercel serverless functions
create table if not exists public.rate_limits (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  kind text not null default 'api',
  window_start timestamptz not null,
  count integer not null default 0
);

create unique index if not exists rate_limits_user_kind_window_idx
  on public.rate_limits (user_id, kind, window_start);

create index if not exists rate_limits_window_idx
  on public.rate_limits (window_start desc);

alter table public.rate_limits enable row level security;

create or replace function public.check_and_increment_rate_limit(
  p_user_id uuid,
  p_kind text,
  p_minute_limit integer,
  p_day_limit integer
)
returns table(
  allowed boolean,
  limit_reason text,
  minute_count integer,
  day_count integer,
  retry_after_seconds integer
)
language plpgsql
security definer
set search_path = public
as $$
declare
  v_now timestamptz := now();
  v_day_start timestamptz := date_trunc('day', v_now at time zone 'UTC') at time zone 'UTC';
  v_minute_start timestamptz := date_trunc('minute', v_now at time zone 'UTC') at time zone 'UTC';
  v_target_window timestamptz;
  v_day_total integer := 0;
  v_cur_count integer := 0;
begin
  if p_kind not in ('api', 'search', 'image') then
    raise exception 'Invalid rate limit kind: %', p_kind;
  end if;

  v_target_window := case when p_kind = 'api' then v_minute_start else v_day_start end;

  perform pg_advisory_xact_lock(hashtext(p_user_id::text || ':' || p_kind));

  select coalesce(sum(r.count), 0)::integer
    into v_day_total
    from public.rate_limits r
   where r.user_id = p_user_id
     and r.kind = p_kind
     and r.window_start >= v_day_start;

  if v_day_total >= p_day_limit then
    return query select
      false,
      'day_limit'::text,
      0,
      v_day_total,
      greatest(1, ceil(extract(epoch from ((v_day_start + interval '1 day') - v_now)))::integer);
    return;
  end if;

  if p_kind = 'api' then
    select coalesce(r.count, 0)::integer
      into v_cur_count
      from public.rate_limits r
     where r.user_id = p_user_id
       and r.kind = p_kind
       and r.window_start = v_target_window;

    if coalesce(v_cur_count, 0) >= p_minute_limit then
      return query select
        false,
        'minute_limit'::text,
        v_cur_count,
        v_day_total,
        greatest(1, ceil(extract(epoch from ((v_minute_start + interval '1 minute') - v_now)))::integer);
      return;
    end if;
  end if;

  insert into public.rate_limits (user_id, kind, window_start, count)
  values (p_user_id, p_kind, v_target_window, 1)
  on conflict (user_id, kind, window_start)
  do update set count = public.rate_limits.count + 1
  returning public.rate_limits.count into v_cur_count;

  return query select
    true,
    'ok'::text,
    v_cur_count,
    v_day_total + 1,
    0;
end;
$$;

revoke all on function public.check_and_increment_rate_limit(uuid, text, integer, integer) from public;
grant execute on function public.check_and_increment_rate_limit(uuid, text, integer, integer) to service_role;
```

> **Note:** Your backend uses `SUPABASE_KEY` (secret / `service_role` key) server-side, so keep RLS enabled with no public policies on `rate_limits`—end users cannot read or tamper with rate-limit counters directly. If upgrading an existing deployment, also run:
> ```sql
> alter table public.messages add column if not exists visual_meta jsonb;
> ```

If you are setting up a fresh Supabase database, ensure `chats` and `messages` also exist with `user_id`:

```sql
create table if not exists public.chats (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references auth.users(id) on delete cascade,
  title text not null default 'New chat',
  created_at timestamptz not null default now()
);

create table if not exists public.messages (
  id uuid primary key default gen_random_uuid(),
  chat_id uuid not null references public.chats(id) on delete cascade,
  role text not null check (role in ('user', 'assistant')),
  content text not null,
  lang text,
  speech text,
  diagram_svg text,
  image_url text,
  visual_meta jsonb,
  created_at timestamptz not null default now()
);
```

---

## 2. Configure Supabase Auth Redirect URLs

In **Supabase Dashboard → Authentication → URL Configuration**:
1. Set **Site URL** to your production Vercel URL, e.g. `https://your-study-buddy.vercel.app`.
2. Add both your production URL and preview/custom domains to **Redirect URLs**:
   - `https://your-study-buddy.vercel.app`
   - `https://your-study-buddy.vercel.app/**`

This ensures email confirmations and **Forgot password?** links using `window.location.origin` redirect back to your deployed app.

---

## 3. Set Vercel Environment Variables

In **Vercel Project → Settings → Environment Variables**, add:

| Variable | Required | Purpose |
| --- | --- | --- |
| `GEMINI_API_KEY` | Yes | Google Gemini API key (backend only) |
| `GROQ_API_KEY` | Yes | Groq Whisper transcription API key (backend only) |
| `SUPABASE_URL` | Yes | Your Supabase project URL (`https://xxxx.supabase.co`) |
| `SUPABASE_KEY` | Yes | Supabase **secret / `service_role`** key (**backend only — never expose to browser**) |
| `SUPABASE_PUBLISHABLE_KEY` | Yes | Supabase publishable / anon key returned by `/api/auth-config` for client auth |
| `GEMINI_MODEL` | Optional | Primary Gemini model (defaults to `gemini-3.5-flash-lite`) |
| `GEMINI_SEARCH_MODEL` | Optional | Search grounding model (defaults to `GEMINI_MODEL` / `gemini-3.5-flash-lite`) |
| `GEMINI_IMAGE_MODEL` | Optional | Image generation model used only when the user explicitly requests an AI illustration (defaults to `gemini-3.1-flash-image`, 20/day cap) |
| `ALLOWED_ORIGINS` | Yes (Prod) | Comma-separated allowed CORS origins, e.g. `https://your-study-buddy.vercel.app` |

---

## 4. Deploy to Vercel

1. Push this repository to GitHub/GitLab/Bitbucket (verify `.env` is ignored by `.gitignore` and never committed).
2. Import the repository in **Vercel → Add New Project**.
   - Framework Preset: **Other** (Vercel automatically detects `public/` + `main.py`).
   - Do **not** set a custom Build Command or Output Directory; leave defaults so `public/` serves static files and `main.py` deploys on `/api/*`.
3. Add the Environment Variables from Step 3 and click **Deploy**.
4. Verify after deployment:
   - `GET https://your-domain.vercel.app/api/health` returns `{"status":"ok"}`.
   - `https://your-domain.vercel.app/` loads the light-theme Study Buddy app.

---

## 5. Run Locally

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Then open `http://127.0.0.1:8000`.
