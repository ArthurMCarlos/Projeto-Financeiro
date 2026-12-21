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

Com o servidor ativo, o agendador verifica a cada 30 minutos se passaram seis horas desde a sincronização. O botão manual consulta os dados disponíveis na Pluggy. Desconectar no Fluxy preserva o histórico e interrompe novas importações da conta. Revogue a autorização separadamente no provedor.

## Revisão dos lançamentos

A conciliação manual usa conta, data, valor e descrição normalizada. Descrições diferentes podem exigir revisão. Transferências com titularidade confirmada precisam de duas pontas inequívocas no mesmo dia e valor. Sem par, ficam fora de receitas e despesas. Sem informação de titularidade, revise a classificação.

Corrija a categoria de uma despesa importada para orientar lançamentos futuros do mesmo estabelecimento. Recorrências são estimativas e não criam débitos. Excluir um lançamento importado pode fazer com que ele entre novamente na próxima leitura. A ausência de um lançamento no extrato não apaga o histórico local.
