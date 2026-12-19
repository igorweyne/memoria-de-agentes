-- Cérebro compartilhado: tabelas, privacidade (RLS) e busca híbrida.
--
-- Regras de privacidade que este arquivo garante:
--   * toda linha tem dono e visibilidade ('compartilhado' ou 'privado');
--   * lê quem é dono, ou qualquer usuário logado se a linha for compartilhada;
--   * só o dono grava, muda ou apaga;
--   * o papel anônimo não lê nada;
--   * pedaço e fato herdam dono e visibilidade da fonte (não dá para pendurar
--     um pedaço na fonte de outro usuário);
--   * a busca é security invoker: roda com o login de quem pergunta, e o RLS vale.

-- Extensões ------------------------------------------------------------------

create extension if not exists vector with schema extensions;
create extension if not exists unaccent with schema extensions;

-- Busca de texto em português, sem acento: "decisão" acha "decisao" e o contrário.
-- to_tsvector com configuração explícita é imutável, então serve em coluna gerada.
create text search configuration public.pt_sem_acento (copy = pg_catalog.portuguese);
alter text search configuration public.pt_sem_acento
  alter mapping for hword, hword_part, word
  with extensions.unaccent, portuguese_stem;

-- Fontes: uma sessão do Claude Code ou uma reunião, inteira ---------------------

create table public.fontes (
  id                 uuid primary key default gen_random_uuid(),
  origem             text not null check (origem in ('sessao', 'reuniao')),
  id_externo         text not null,               -- session_id ou ID da reunião
  dono               uuid not null default auth.uid() references auth.users (id) on delete cascade,
  visibilidade       text not null default 'compartilhado'
                       check (visibilidade in ('compartilhado', 'privado')),
  iniciada_em        timestamptz,                 -- também é a data de referência das datas relativas
  terminada_em       timestamptz,
  projeto            text,                        -- pasta onde a sessão rodou
  titulo             text,
  texto              text,                        -- texto limpo inteiro, depois do filtro
  link_original      text,                        -- caminho do .jsonl ou link da reunião
  turnos_processados integer not null default 0,  -- sessão retomada cresce: reprocessa só o que é novo
  registrado_em      timestamptz not null default now(),
  atualizado_em      timestamptz not null default now(),
  unique (origem, id_externo)                     -- gravar duas vezes deixa um registro só
);

-- Pedaços: uma troca (pergunta e resposta) por pedaço, com o contexto do Haiku ----

create table public.pedacos (
  id            bigint primary key generated always as identity,
  fonte_id      uuid not null references public.fontes (id) on delete cascade,
  ordem         integer not null,
  texto         text not null,
  contexto      text,                             -- 50 a 100 tokens que situam o pedaço
  fts           tsvector generated always as (
                  to_tsvector('public.pt_sem_acento'::regconfig,
                              coalesce(contexto, '') || ' ' || texto)
                ) stored,
  embedding     extensions.vector(1024),          -- Voyage voyage-4
  dono          uuid not null references auth.users (id) on delete cascade,
  visibilidade  text not null check (visibilidade in ('compartilhado', 'privado')),
  registrado_em timestamptz not null default now(),
  unique (fonte_id, ordem)
);

-- Fatos: decisão, promessa, tarefa, com as duas linhas do tempo (Zep) ----------

create table public.fatos (
  id              bigint primary key generated always as identity,
  fonte_id        uuid not null references public.fontes (id) on delete cascade,
  pedaco_id       bigint references public.pedacos (id) on delete set null,
  tipo            text not null check (tipo in ('decisao', 'promessa', 'tarefa', 'fato')),
  assunto         text not null,
  texto           text not null,
  pessoa          text,
  prazo           date,
  situacao        text check (situacao in ('aberta', 'cumprida', 'cancelada')),
  -- linha do mundo: quando o fato valeu
  valido_desde    timestamptz,
  valido_ate      timestamptz,                    -- nulo = vigente
  -- linha do sistema: quando o cérebro soube e quando marcou como superado
  registrado_em   timestamptz not null default now(),
  expirado_em     timestamptz,
  substituido_por bigint references public.fatos (id) on delete set null,
  fts             tsvector generated always as (
                    to_tsvector('public.pt_sem_acento'::regconfig,
                                assunto || ' ' || texto || ' ' || coalesce(pessoa, ''))
                  ) stored,
  embedding       extensions.vector(1024),
  dono            uuid not null references auth.users (id) on delete cascade,
  visibilidade    text not null check (visibilidade in ('compartilhado', 'privado'))
);

-- Índices ---------------------------------------------------------------------

create index on public.fontes (dono);
create index on public.pedacos (fonte_id);
create index on public.pedacos (dono);
create index on public.pedacos using gin (fts);
create index on public.pedacos using hnsw (embedding extensions.vector_cosine_ops);
create index on public.fatos (fonte_id);
create index on public.fatos (pedaco_id);
create index on public.fatos (substituido_por);
create index on public.fatos (dono);
create index on public.fatos (assunto, pessoa) where valido_ate is null;
create index on public.fatos using gin (fts);
create index on public.fatos using hnsw (embedding extensions.vector_cosine_ops);

-- Herança de dono e visibilidade ----------------------------------------------
-- Pedaço e fato copiam dono e visibilidade da fonte. Roda com o login de quem
-- grava (security invoker): se a fonte não é dele, a gravação é recusada.

create function public.herdar_da_fonte()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  f record;
begin
  select dono, visibilidade into f from public.fontes where id = new.fonte_id;
  if not found or f.dono is distinct from auth.uid() then
    raise exception 'fonte % não existe ou não é sua', new.fonte_id;
  end if;
  new.dono := f.dono;
  new.visibilidade := f.visibilidade;
  return new;
end;
$$;

create trigger pedacos_herdar_da_fonte
  before insert or update of fonte_id, dono, visibilidade on public.pedacos
  for each row execute function public.herdar_da_fonte();

create trigger fatos_herdar_da_fonte
  before insert or update of fonte_id, dono, visibilidade on public.fatos
  for each row execute function public.herdar_da_fonte();

create function public.marcar_atualizacao()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.atualizado_em := now();
  return new;
end;
$$;

create trigger fontes_marcar_atualizacao
  before update on public.fontes
  for each row execute function public.marcar_atualizacao();

-- Marcar uma fonte como #privado (ou voltar a compartilhar) leva os pedaços e
-- os fatos junto. Roda DEPOIS da mudança na fonte, para a herança acima já ler
-- a visibilidade nova.
create function public.propagar_visibilidade()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  update public.pedacos set visibilidade = new.visibilidade where fonte_id = new.id;
  update public.fatos   set visibilidade = new.visibilidade where fonte_id = new.id;
  return null;
end;
$$;

create trigger fontes_propagar_visibilidade
  after update of visibilidade on public.fontes
  for each row
  when (new.visibilidade is distinct from old.visibilidade)
  execute function public.propagar_visibilidade();

-- RLS -------------------------------------------------------------------------

alter table public.fontes  enable row level security;
alter table public.pedacos enable row level security;
alter table public.fatos   enable row level security;

-- Anônimo não toca em nada; só usuário logado.
revoke all on public.fontes, public.pedacos, public.fatos from anon;

create policy "ler: meu ou compartilhado" on public.fontes
  for select to authenticated
  using (dono = (select auth.uid()) or visibilidade = 'compartilhado');
create policy "gravar: só como dono" on public.fontes
  for insert to authenticated
  with check (dono = (select auth.uid()));
create policy "mudar: só o dono" on public.fontes
  for update to authenticated
  using (dono = (select auth.uid()))
  with check (dono = (select auth.uid()));
create policy "apagar: só o dono" on public.fontes
  for delete to authenticated
  using (dono = (select auth.uid()));

create policy "ler: meu ou compartilhado" on public.pedacos
  for select to authenticated
  using (dono = (select auth.uid()) or visibilidade = 'compartilhado');
create policy "gravar: só como dono" on public.pedacos
  for insert to authenticated
  with check (dono = (select auth.uid()));
create policy "mudar: só o dono" on public.pedacos
  for update to authenticated
  using (dono = (select auth.uid()))
  with check (dono = (select auth.uid()));
create policy "apagar: só o dono" on public.pedacos
  for delete to authenticated
  using (dono = (select auth.uid()));

create policy "ler: meu ou compartilhado" on public.fatos
  for select to authenticated
  using (dono = (select auth.uid()) or visibilidade = 'compartilhado');
create policy "gravar: só como dono" on public.fatos
  for insert to authenticated
  with check (dono = (select auth.uid()));
create policy "mudar: só o dono" on public.fatos
  for update to authenticated
  using (dono = (select auth.uid()))
  with check (dono = (select auth.uid()));
create policy "apagar: só o dono" on public.fatos
  for delete to authenticated
  using (dono = (select auth.uid()));

-- Busca híbrida (palavra + sentido, fusão RRF) ----------------------------------
-- Padrão oficial do Supabase (guides/ai/hybrid-search), em português sem acento,
-- com distância de cosseno. SECURITY INVOKER: só vê o que o RLS deixa quem pergunta ver.

create function public.buscar_hibrido(
  pergunta         text,
  pergunta_vetor   extensions.vector(1024),
  quantos          integer default 20,
  peso_palavra     float default 1,
  peso_sentido     float default 1,
  rrf_k            integer default 50
)
returns table (
  pedaco_id     bigint,
  fonte_id      uuid,
  ordem         integer,
  texto         text,
  contexto      text,
  origem        text,
  titulo        text,
  projeto       text,
  iniciada_em   timestamptz,
  link_original text,
  dono          uuid,
  visibilidade  text,
  pontuacao     float
)
language sql
stable
security invoker
set search_path = ''
as $$
with por_palavra as (
  select p.id,
         row_number() over (
           order by ts_rank_cd(p.fts, websearch_to_tsquery('public.pt_sem_acento'::regconfig, pergunta)) desc
         ) as posicao
  from public.pedacos p
  where p.fts @@ websearch_to_tsquery('public.pt_sem_acento'::regconfig, pergunta)
  order by posicao
  limit least(quantos, 50) * 2
),
por_sentido as (
  select p.id,
         row_number() over (order by p.embedding operator(extensions.<=>) pergunta_vetor) as posicao
  from public.pedacos p
  where p.embedding is not null
  order by posicao
  limit least(quantos, 50) * 2
),
fundido as (
  select coalesce(a.id, b.id) as id,
         coalesce(1.0 / (rrf_k + a.posicao), 0.0) * peso_palavra
       + coalesce(1.0 / (rrf_k + b.posicao), 0.0) * peso_sentido as pontuacao
  from por_palavra a
  full outer join por_sentido b on a.id = b.id
)
select p.id, p.fonte_id, p.ordem, p.texto, p.contexto,
       f.origem, f.titulo, f.projeto, f.iniciada_em, f.link_original,
       p.dono, p.visibilidade, fu.pontuacao
from fundido fu
join public.pedacos p on p.id = fu.id
join public.fontes  f on f.id = p.fonte_id
order by fu.pontuacao desc
limit least(quantos, 50)
$$;

revoke execute on function public.buscar_hibrido from public, anon;
grant  execute on function public.buscar_hibrido to authenticated;
revoke execute on function public.herdar_da_fonte, public.propagar_visibilidade,
  public.marcar_atualizacao from public, anon;
