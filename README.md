# Dog Optimizer

Otimizador simples para Windows, com tema preto e roxo.

## O que ele faz

- **Otimizar PC**: apaga arquivos temporários, limpa o cache de DNS e ativa o plano de energia "Alto desempenho".
- **Modo jogo**: ativa o "Alto desempenho" e dá prioridade alta ao processo do jogo escolhido.
- **Restaurar padrão**: volta o plano de energia para "Equilibrado".

Ele não encerra processos sozinho, não altera o registro e não desativa antivírus.

## Gerar o .exe (Windows)

1. Instale o Python 3.10 ou mais novo em https://www.python.org (marque "Add Python to PATH").
2. Coloque `dog_optimizer.py` e `build.bat` na mesma pasta.
3. Dê dois cliques em `build.bat`.
4. O executável fica em `dist\DogOptimizer.exe`.

## Rodar sem gerar o .exe

```
python -m pip install psutil
python dog_optimizer.py
```

## Distribuir para outras pessoas

- Envie o `DogOptimizer.exe` (pode ser pelo Google Drive, GitHub Releases etc.).
- Como o app não tem assinatura digital paga, o Windows pode mostrar um aviso do SmartScreen. Quem baixar deve clicar em "Mais informações" e depois em "Executar assim mesmo".
- O app pede permissão de administrador ao abrir (necessário para alguns ajustes).

## Personalização rápida

No topo de `dog_optimizer.py` estão as cores (`PURPLE`, `BG`, etc.) e o nome do app (`APP_NAME`).
