-- Corte no lado "sentido" da busca híbrida.
-- A busca por vetor sempre devolve o vizinho mais perto, mesmo sem relação; com ela
-- ligada, "receita de bolo" trazia sessões sobre outra coisa e o "não sei" sumia.
-- Medição em 116 pedaços reais (voyage-4, cosseno): perguntas com
-- resposta no cérebro deram 0,49 a 0,70 no melhor pedaço; perguntas sem relação,
-- 0,17 a 0,31. O conector passa sentido_minimo = 0,40.
-- A função ganha um parâmetro, então a antiga sai antes (senão ficariam duas).
-- Continua security invoker: o RLS vale para quem pergunta.

drop function if exists public.buscar_hibrido(text, extensions.vector, integer, double precision, double precision, integer);

create function public.buscar_hibrido(
  pergunta         text,
  pergunta_vetor   extensions.vector(1024),
  quantos          integer default 20,
  peso_palavra     float default 1,
  peso_sentido     float default 1,
  rrf_k            integer default 50,
  sentido_minimo   float default 0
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
  pontuacao     float,
  similaridade  float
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
perto as (
  select p.id, 1 - (p.embedding operator(extensions.<=>) pergunta_vetor) as similaridade
  from public.pedacos p
  where p.embedding is not null
    and pergunta_vetor is not null
  order by p.embedding operator(extensions.<=>) pergunta_vetor
  limit least(quantos, 50) * 2
),
por_sentido as (
  select id, similaridade, row_number() over (order by similaridade desc) as posicao
  from perto
  where similaridade >= sentido_minimo
),
fundido as (
  select coalesce(a.id, b.id) as id,
         coalesce(1.0 / (rrf_k + a.posicao), 0.0) * peso_palavra
       + coalesce(1.0 / (rrf_k + b.posicao), 0.0) * peso_sentido as pontuacao,
         b.similaridade
  from por_palavra a
  full outer join por_sentido b on a.id = b.id
)
select p.id, p.fonte_id, p.ordem, p.texto, p.contexto,
       f.origem, f.titulo, f.projeto, f.iniciada_em, f.link_original,
       p.dono, p.visibilidade, fu.pontuacao, fu.similaridade
from fundido fu
join public.pedacos p on p.id = fu.id
join public.fontes  f on f.id = p.fonte_id
order by fu.pontuacao desc
limit least(quantos, 50)
$$;

revoke execute on function public.buscar_hibrido from public, anon;
grant  execute on function public.buscar_hibrido to authenticated;
