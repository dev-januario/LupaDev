# 🔍 Lupa — zoom de região ao vivo

Amplia uma área da tela **em tempo real** e mostra ela ocupando a tela inteira.
Feito pra assistir vídeo/detalhes de perto: você marca a área e ela vira a tela
cheia, sem abrir "um app que mostra a tela dentro dele".

## Como usar

```bash
cd "Área de trabalho/Estudos/LupaDev"
./lupa.sh
```

Ou direto:

```bash
python3 lupa.py
```

### Fluxo

1. Roda o comando acima.
2. Aparece um **seletor de tela** — escolha qual monitor ampliar
   (clique no botão ou aperte o número `1`, `2`, ...).
3. Aparece uma **cortina com a tela visível** (levemente escurecida). **Arraste
   o mouse** marcando a área desejada — dá pra ver o que está selecionando.
4. Ao **soltar**, a área escolhida **ocupa a tela cheia, ao vivo**.
5. Para fechar: aperte **Esc** (ou clique na tela ampliada).

> A ampliação abre no **mesmo monitor** que você escolheu no seletor. O zoom
> mantém a proporção da área marcada e completa com faixas pretas (não distorce).

## Opções

```bash
python3 lupa.py                          # seletor de tela + seleção
python3 lupa.py --monitor 1              # pula o seletor, usa o monitor 1
python3 lupa.py --autoregion 100,100,640,360   # abre direto numa região X,Y,W,H
python3 lupa.py --selftest               # testa o motor de captura
```

## ⚠️ Importante (Python 3.12)

Neste computador (Ubuntu 24.04) o interpretador é o **Python 3.12** (`python3`),
que já tem o GTK/PyGObject. Use `./lupa.sh` (que acha o Python certo) ou
`python3 lupa.py`.

O pacote `python3-gi-cairo` foi instalado no nível do usuário (em
`~/.local/lib/python3.12/site-packages/gi/`), sem necessidade de sudo.

## Como funciona (resumo técnico)

- **Seletor de tela:** lista os monitores via GDK e deixa você escolher qual ampliar.
- **Cortina visível:** em vez de uma tela preta, é desenhada uma **foto da tela**
  (snapshot) levemente escurecida — o efeito "translúcido" funciona mesmo sem
  compositor (aqui não há `_NET_WM_CM_S0`).
- **Região correta:** a área selecionada é convertida para coordenadas de tela
  somando a **origem do monitor escolhido** (não a posição da janela) — evita
  ampliar a tela errada.
- **Captura sem "efeito espelho":** pega a imagem **direto da janela de origem**
  (via XID) e **exclui a própria cortina**, então a lupa nunca aparece dentro de
  si mesma. Roda a **100+ fps**.
- **Zoom ao vivo:** um `GLib.timeout` (~60 fps) recaptura a região, escala com
  `scale_simple` (bilinear) e desenha na tela cheia com letterbox.
- **Nunca fica preto:** se a região não tiver janela de app, usa o snapshot limpo
  da tela como conteúdo (em vez de preto).
- **Sem congelar o vídeo:** verificado que a janela de origem continua animando
  mesmo com a lupa por cima (não há throttling de oclusão aqui).
- **Esc confiável SEM travar o teclado:** captura **apenas a tecla Esc** no X
  (`XGrabKey`), então você pode **continuar digitando/fazendo anotações na outra
  tela** normalmente enquanto a lupa está ativa. (Um grab global de teclado, como
  o de antes, bloquearia o teclado do sistema inteiro.)

## Requisitos

- Sessão gráfica **X11** (não Wayland).
- Python com **PyGObject/GTK3** (`python3-gi`) e **python-xlib** (para o Esc).
- `xdotool`, `xwininfo`, `xprop` (geralmente já vêm no Ubuntu).

Testado no Ubuntu 22.04, GNOME Shell, 2 monitores (1920x1200 + 1920x1080).