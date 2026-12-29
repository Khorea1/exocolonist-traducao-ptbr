# I Was a Teenage Exocolonist — tradução PT-BR (não oficial, parcial)

Tradução de fã, **não oficial**, dos arquivos de história de
*I Was a Teenage Exocolonist* (Northway Games / Finji) para português brasileiro.

> **Requer uma cópia legítima do jogo.** Este repositório não contém o jogo,
> executáveis nem assets. Contém apenas os arquivos de história traduzidos
> necessários para aplicar a tradução sobre uma cópia legítima, no formato de
> mod de texto suportado pelo próprio jogo.

> **Build suportada:** esta tradução usa o suporte oficial a mods de texto
> do jogo e requer uma build com menu de mods (agosto/2026 em diante) para
> ser ativada por esse menu. Veja a seção Instalação abaixo.

## Estado

- **Parcial:** 27 dos 29 arquivos `Stories/*.exo` traduzidos
  (`example.exo` e `unimplemented_memories.exo` ficaram de fora).
- Cobertura de arquivo não é garantia de qualidade: trechos podem estar em
  inglês, soar estranhos ou conter erros. Revisão humana ainda é necessária.
- Só os arquivos de história estão traduzidos. Interface/menus do jogo
  **não** estão cobertos por esta tradução.
- Os `.exo` são arquivos completos do jogo com o texto traduzido, então
  misturam estrutura/comentários originais com a tradução — é o formato que o
  sistema de mods de texto do jogo espera. Nenhum arquivo original em inglês
  é distribuído separadamente aqui.

## Método (uso de IA)

A tradução foi gerada com ajuda de IA local: o script em
[`tools/exo_translate_v4_5.py`](tools/exo_translate_v4_5.py) usa Ollama com o
modelo `translategemma:12b` (e translate-shell), preservando a sintaxe
Exoscript fora dos pedidos de tradução. Não é uma tradução humana revisada —
trate como rascunho jogável e reporte erros.

## Instalação

Usa o suporte oficial a mods de texto (build com menu de mods, agosto/2026
em diante):

1. Faça backup dos seus saves.
2. Baixe/clone este repositório para dentro da pasta `Mods`, ao lado da
   pasta `Savegames`:
   - Windows: `Documentos\Exocolonist\Mods\exocolonist-traducao-ptbr`
   - Linux: `~/Exocolonist/Mods/exocolonist-traducao-ptbr`
     (ajuste se os seus saves morarem em outro lugar)
3. A estrutura precisa ficar assim: `Mods/exocolonist-traducao-ptbr/Stories/*.exo`.
   Arquivos extras (`README.md`, `tools/`) são ignorados pelo jogo.
4. Abra o jogo, ative o mod no menu de mods e reinicie o jogo.

Alternativa manual (sem menu de mods): copie os arquivos de `Stories/` por
cima de `Exocolonist_Data/StreamingAssets/Stories/` na pasta do jogo,
**fazendo backup dos originais antes**. Nesse caso, para remover, restaure
os arquivos originais (ou verifique a integridade dos arquivos na loja).

## Remoção

Desative o mod no menu de mods e reinicie, ou apague a pasta
`Mods/exocolonist-traducao-ptbr`. Saves não são tocados pela tradução, mas
backup antes de instalar continua sendo boa ideia.

## Compatibilidade

- Feita e usada numa cópia Linux do jogo em dezembro/2026.
- O formato `Stories/*.exo` é o mesmo em qualquer loja; compatibilidade com
  cada versão/build específico **não** foi verificada exaustivamente. Se o
  jogo atualizar os arquivos de história, esta tradução pode ficar
  desatualizada ou quebrar eventos — nesse caso, desative o mod.
- Não usa ExoLoader; é só mod de texto.

## Reportar erro de tradução

Achou um trecho errado, em inglês ou que soa estranho? Abra uma issue neste
repositório incluindo, na medida do possível:

- **Arquivo:** o `.exo` onde o trecho está (por exemplo,
  `Stories/nome_do_arquivo.exo`), se souber;
- **Cena/personagem:** em que cena o trecho aparece e quem está falando;
- **Trecho atual:** o texto exatamente como aparece hoje na tradução;
- **Sugestão:** como você acha que deveria ficar — ou, se não tiver uma
  sugestão pronta, o que soou estranho no trecho.

Com arquivo, cena e trecho atual dá para localizar o erro sem precisar
rejogar a cena inteira; a sugestão acelera a correção.

## Contribuindo

Correções de tradução são bem-vindas via issue ou pull request, citando o
arquivo e o trecho. Ao editar `.exo`, preserve a sintaxe Exoscript
(macros `[...]`, linhas de controle `~`, `=`, etc.).

## Direitos

*I Was a Teenage Exocolonist* e seu texto original pertencem aos seus
respectivos detentores (Northway Games / Finji). Este é um projeto de fã,
sem afiliação nem endosso. Nenhuma licença é concedida sobre o texto do
jogo; o script em `tools/` é publicado para transparência do método.
