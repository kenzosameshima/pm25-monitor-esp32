# Evidências do TCC

Esta pasta reúne o que permite conferir os números do TCC sem depender dos bancos de dados originais.

## Conteúdo

| Pasta | O que contém |
|---|---|
| `testes/` | Log completo da execução da suíte automatizada do servidor (`pytest-server-windows-2026-12-18.log`). |
| `hashes/` | `SHA256SUMS.txt`: SHA-256 dos três bancos congelados e do log de testes. |
| `analises/rodada-final-2026-11-14/` | Saídas dos scripts de análise sobre o banco de 09/10 a 14/11/2026: métricas operacionais, comparação com a estação da CETESB, perfis, previsões e análise por dobra. |
| `analises/validacao-prospectiva-v2/` | Validação prospectiva das versões em produção (ridge v0 e v1, ridge, gradient boosting e MLP v2) com as previsões gravadas pelo job horário entre 15/11 e 24/11/2026 (banco de 11/11 a 23/11): CSV das horas avaliadas por nó, script (`validacao_prospectiva.py`) e incerteza do ganho sobre a persistência (usa `incerteza_ganho.py`). |
| `analises/concordancia/` | Saídas da comparação entre os dois nós lado a lado (11/11 a 23/11/2026). |
| `analises/rodada-final-2026-11-14/incerteza/` | Incerteza do ganho de previsão sobre a persistência: previsões horárias da validação e do teste final (`previsoes_validacao_e_teste.csv`), scripts (`dump_previsoes.py`, `incerteza_ganho.py`), resultados em JSON (intervalos por bootstrap em blocos e teste de Diebold-Mariano) conferência com o relatório da rodada e, em `sementes/`, a incerteza do ganho da MLP para cada uma das cinco sementes (`incerteza_mlp_sementes.py`). |
| `analises/rodada-final-2026-11-14/ablacao/` | Ablação do Ridge por grupo de variáveis (só o nível, defasagens de PM2,5, com e sem hora do dia, com e sem umidade e temperatura, sem defasagens) sobre o banco da rodada final: script (`ablacao.py`, que confere o RMSE do modelo completo com o relatório), previsões horárias, ganho sobre a persistência com intervalo por bootstrap em blocos e teste de Diebold-Mariano de cada variante contra o modelo completo (JSON e `ablacao.log`). |
| `analises/rodada-final-2026-11-14/horas-suspeitas/` | Validação da regra de horas suspeitas (82 horas, 20 episódios) e sensibilidade da análise: caracterização das leituras (zeros por tipo de hora e por faixa da média horária, hora do dia, relação com reinícios), resíduo do nó 1 contra a CETESB nas horas suspeitas, as horas suspeitas do nó 2 lidas no nó 1 e sete regras alternativas (concordância com a CETESB e ganho do Ridge). Script (`horas_suspeitas.py`, que confere os hashes dos bancos e reproduz o ganho de 7,8% do teste final), JSON e `horas_suspeitas.log`. |
| `analises/operacao-no-02/` | Operação do nó 2 em quatro janelas (31 dias originais, janela efetiva de 21/10 a 23/11, zona sul de 21/10 a 10/11 e lado a lado de 12/11 a 23/11) com as mesmas métricas operacionais e analíticas do nó 1 (`periodo.json`, completude diária, perfis por hora e por dia da semana), comparação dos dois nós com a referência da CETESB nas mesmas horas (`comparar_nos_cetesb.py`) e lacunas longas e ciclo de reinícios do nó 2 (`lacunas_e_reinicios_no-02.py`, com o hash do banco conferido). |

## Por que os bancos (`.db`) não estão no repositório

Os bancos congelados guardam, para cada requisição recebida, o endereço IP de origem do nó, que é um dado pessoal de quem hospedou o equipamento. Por isso ficam fora do repositório e são entregues à banca em separado. Os hashes abaixo servem para confirmar que a cópia recebida é exatamente a usada nas análises.

## Como conferir

Linux ou WSL, na pasta `hashes/`, com os arquivos `.db` na mesma pasta:

```
sha256sum -c SHA256SUMS.txt
```

PowerShell, para um arquivo por vez:

```
Get-FileHash .\pm25-congelado-2026-10-09_2026-11-14.db -Algorithm SHA256
```

O valor deve ser igual ao da linha correspondente em `SHA256SUMS.txt`.

## Como reproduzir os testes

```
cd server
python -m pytest -p no:cacheprovider -p no:randomly -v --durations=5
```

O módulo `tests/test_result_figures.py` é ignorado se o `matplotlib` não estiver instalado (`requirements-figures.txt`).
