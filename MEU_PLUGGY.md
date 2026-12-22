# Meu Pluggy no Fluxy

O padrão é desligado (`PLUGGY_MODE=off`). A integração é de leitura e cobre contas bancárias em reais e lançamentos efetivados dos últimos 90 dias. Não inclui cartões, investimentos ou pagamentos.

## Simulação local

Use um processo separado, sem MongoDB e sem credenciais reais. Com as dependências instaladas, execute no PowerShell em ambiente de desenvolvimento:

```powershell
$env:PLUGGY_MODE='demo'
$env:MONGODB_URI=''
$env:SECRET_KEY=[guid]::NewGuid().ToString('N')
py -m flask --app app run --host 127.0.0.1 --port 5004
```

Confira em /health se o armazenamento é em memória. Em /login.html, faça um cadastro fictício. Em **Contas → Conectar banco**, selecione os dois bancos e confirme **Conectar e importar**. Espere nove lançamentos, uma transferência própria e duas recorrências. Clique em **Sincronizar agora** e confira se os contadores voltam a zero. O processo perde os dados em memória ao encerrar.

## Ativação real futura

1. Faça backup do banco. Siga o [guia pessoal do Meu Pluggy](https://docs.pluggy.ai/pt/docs/guides/meu-pluggy-personal-use) para autorizar as instituições e selecionar as conexões em Acesso à API.
2. Configure somente no backend os segredos PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET e PLUGGY_ITEM_IDS (IDs separados por vírgula). Defina PLUGGY_OWNER_ID como o _id em texto do seu usuário no MongoDB do Fluxy. Verifique SECRET_KEY forte e persistente e MONGODB_URI. Nunca publique as chaves no frontend, Git ou chat.
3. Defina PLUGGY_MODE=live e reinicie o backend. Confira a prévia antes de vincular uma conta. Ao vincular uma existente, o saldo do banco prevalece e o saldo inicial é ajustado para conciliar o histórico. Comece com uma conta e revise as movimentações.

O Fluxy verifica as contas na inicialização do servidor no Render, ao abrir ou voltar ao painel e a cada 30 minutos com o servidor ativo. Verificações comuns próximas usam os últimos 10 minutos de cache. Uma mudança no saldo, situação ou data do Pluggy dispara a leitura conjunta dos extratos. Após seis horas sem leitura completa, a próxima verificação refaz a consulta. O botão manual consulta o último extrato disponível sem forçar atualização no banco.

Em Contas, a data do Meu Pluggy usa lastUpdatedAt da conexão ou updatedAt da conta. O aviso de atraso aparece após 24 horas. Pendências ficam separadas e são substituídas na próxima leitura completa. Somente lançamentos efetivados entram nos totais. Desconectar no Fluxy preserva o histórico e interrompe novas importações da conta. Revogue a autorização separadamente no provedor.

## Webhook

No Passport, registre uma vez o evento item/updated no endereço HTTPS do backend com o caminho /api/pluggy/webhook. Se o painel aceitar cabeçalhos personalizados, defina X-Fluxy-Secret e o mesmo valor em PLUGGY_WEBHOOK_SECRET no servidor. Sem esse recurso o aviso não tem autenticação de origem. Ele apenas agenda uma consulta para conexões conhecidas. O Fluxy sempre busca os dados na API autenticada e nunca lança valores recebidos pelo webhook. Avisos simultâneos são agrupados e a fila é conferida a cada dois minutos com o serviço ativo.

## Revisão dos lançamentos

### Central de revisão de 90 dias

Em **Contas → Meu Pluggy → Central de revisão**, a consulta usa as conexões já configuradas no Passport e o período de hoje em São Paulo mais os 89 dias anteriores. A central não força atualização das instituições nem cria uma nova assinatura. A sincronização automática bancária existente continua independente.

1. Confira a prévia de entradas, despesas, saldos e alterações bancárias. Os totais consideram contas conectadas e cartões com lançamentos datados. Benefícios e investimentos manuais ficam fora da comparação.
2. Para cartões sem vínculo, escolha o cadastro correto. Após aplicar o vínculo, consulte novamente para revisar as compras. O limite disponível pode ser atualizado separadamente, inclusive para cartões que não retornam compras. Limites ausentes ou zerados não substituem o manual. Um cartão com limite sincronizado não sofre o reset mensal automático até voltar ao controle manual.
3. Revise as sugestões. Transações com valores iguais podem ser distintas. A opção de importar separadamente cria uma compra efetivada com a categoria escolhida. Vincular a um manual conserva o registro original. Compras pendentes e créditos não são importados. A parcela só entra quando efetivada. As parcelas futuras não são projetadas.
4. Em Faturas, passe para caixa apenas os pagamentos cujas despesas já estejam detalhadas. Confira o aviso sobre o lançamento manual relacionado. É possível voltar a contar a fatura. Em Transferências, escolha apenas pares que sejam Pix próprios. A conciliação mantém as duas pontas no extrato.
5. **Simular decisões** lê novamente os dados e calcula o resultado em memória. Se a base ou o extrato mudou, atualize e revise novamente. Decisões desta tela não aplicadas são descartadas ao fechar. A central anterior de cartões tem rascunhos próprios.

O endpoint autenticado `POST /api/bank/hybrid` exige o titular em modo live. As ações `preview` e `simulate` não gravam. Nesta versão, a ação `apply` fica bloqueada no servidor mesmo com a variável de ambiente habilitada. Qualquer liberação futura exige outra publicação autorizada. Exige confirmação, revisão atual, MongoDB com suporte a transações e consulta completa. A aplicação sincroniza o lote bancário mostrado mesmo sem decisões individuais. Compras, limites e ajustes opcionais só entram mediante seleção. Não há exclusão em lote nem substituição dos investimentos. O link `dashboard.html?review=90` abre a Central sem disparar o reset de cartões ou a sincronização de entrada.

A conciliação manual usa conta, data, valor e descrição normalizada. Descrições diferentes podem exigir revisão. Transferências com titularidade confirmada precisam de duas pontas inequívocas no mesmo dia e valor. Sem par, ficam fora de receitas e despesas. Sem informação de titularidade, revise a classificação.

Corrija a categoria de uma despesa importada para orientar lançamentos futuros do mesmo estabelecimento. Recorrências são estimativas e não criam débitos. Excluir um lançamento importado pode fazer com que ele entre novamente na próxima leitura. A ausência de um lançamento no extrato não apaga o histórico local.
