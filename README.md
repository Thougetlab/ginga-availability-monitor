# GINGA-AVAILABILITY-01 — Monitoramento Multi-Operadora Brasil (Read-Only)

Repositório **isolado e sem segredos** dedicado ao monitoramento contínuo da disponibilidade pública do Ginga (`gingaai.bio` e `rgvobzjrdmzfyjcdafvu.supabase.co`) a partir de múltiplas operadoras brasileiras via Globalping + GitHub Actions (**custo R$ 0,00**, independente do computador ligado).

## Classificação de Severidade (Confirmação Dupla `+60s`)

| Veredito | Exit | Condição | Alerta |
| :--- | :-: | :--- | :--- |
| `GREEN` | `0` | `0` falhas em todas as sondas | Fecha eventual Issue aberta (recuperação) |
| `KNOWN_BASELINE_AS47583_ONLY` | `0` | Apenas o blackhole já conhecido `AS47583 → 185.158.133.1` falhou | Registrado no snapshot e resumo (não dispara alarme geral) |
| `TRANSIENT_RECOVERED` | `0` | Falhou na Passagem 1, recuperou em `+60s` | Registrado sem alarme falso |
| `PARTIAL_SINGLE_ISP_PERSISTENT` | `3` | **1** operadora BR (fora `AS47583`) falhou nas 2 passagens | Abre/atualiza Issue **`indisponibilidade-parcial`** |
| `CONFIRMED_GENERAL_OUTAGE` | `2` | **≥ 2** operadoras BR distintas (fora `AS47583`) falharam nas 2 passagens | Abre/atualiza Issue **`indisponibilidade-geral`** + falha o job |

## Segurança e Zero Impacto em Produção
- Somente requisições HTTP `GET` públicas e de leitura.
- Zero credenciais, tokens, cookies ou dados pessoais nos snapshots (retenção de 30 dias via artefatos do Actions).
- Totalmente separado do código e da infraestrutura de produção do Ginga.
- Webhook opcional (Discord/Slack) via secret `ALERT_WEBHOOK_URL` (`https://...`).

## Teste Controlado de Alertas
Execute manualmente na aba **Actions → Run workflow** com **`test_alert = true`** para abrir e fechar automaticamente uma Issue `[TESTE DE ALERTA — NÃO É INCIDENTE REAL]`.
