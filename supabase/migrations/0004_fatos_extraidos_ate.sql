-- Até onde os fatos de cada fonte já foram extraídos. Sessão retomada cresce:
-- a extração seguinte lê só os pedaços com ordem maior que esta.
alter table public.fontes add column fatos_ate integer not null default -1;
comment on column public.fontes.fatos_ate is 'Ordem do último pedaço de onde os fatos já foram extraídos (-1: nenhum). Sessão retomada: só os pedaços novos.';
