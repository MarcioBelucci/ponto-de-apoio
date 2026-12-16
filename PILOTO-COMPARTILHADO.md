# Piloto compartilhado do Ponto de Apoio

O piloto usa Flask e uma base própria em `data/shared-pilot.sqlite3`. A primeira inicialização cadastra uma supervisora, dois mentores e dois alunos fictícios, um para cada mentor. O aplicativo portátil e seu banco continuam independentes.

## Configurar o login por e-mail

1. Use um projeto dedicado no Supabase. Ative o provedor de e-mail e a criação de usuários nele. O Ponto de Apoio aplica sua própria lista de convites antes de solicitar ou validar códigos.
2. Nos modelos de e-mail do Supabase Auth, inclua `{{ .Token }}` para exibir o código numérico no modelo Magic Link e no modelo Confirm Signup, usado na primeira entrada com um endereço novo. Ajuste a expiração do código para dez minutos.
3. Configure o [SMTP do Supabase](https://supabase.com/docs/guides/auth/auth-smtp) para entregar a destinatários externos ao projeto. Use uma chave publicável e deixe as credenciais de SMTP no provedor.
4. Defina as variáveis de ambiente abaixo. Gere a chave de sessão com `python -c "import secrets; print(secrets.token_hex(32))"` e mantenha o valor fora do Git.

| Variável | Valor |
| --- | --- |
| `PILOT_SUPABASE_URL` | URL HTTPS do projeto Supabase |
| `PILOT_SUPABASE_KEY` | Chave publicável do projeto |
| `PILOT_SECRET_KEY` | Chave aleatória e persistente para assinar as sessões |
| `PILOT_SUPERVISOR_EMAIL` | E-mail da supervisora |
| `PILOT_MENTOR_ONE_EMAIL` | E-mail do primeiro mentor |
| `PILOT_MENTOR_TWO_EMAIL` | E-mail do segundo mentor |

No painel do Supabase, clique em Connect e copie a Project URL e a Publishable key. Substitua os dois valores de exemplo abaixo e execute o bloco inteiro na mesma janela:

$env:PILOT_SUPABASE_URL = 'https://SEU-PROJETO.supabase.co'
$env:PILOT_SUPABASE_KEY = 'sb_publishable_SUA_CHAVE'
$env:PILOT_SECRET_KEY = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"

.\.venv\Scripts\python.exe -m flask --app ponto_apoio.pilot:create_pilot run --port 5001

## Rodar e testar

Para um teste local no Windows, execute no PowerShell:

```powershell
.\.venv\Scripts\python.exe -m flask --app ponto_apoio.pilot:create_pilot run --port 5001
```

Abra [http://localhost:5001](http://localhost:5001) em um navegador que aceite cookies seguros em localhost. Use HTTPS e um servidor WSGI de produção se hospedar o piloto para a equipe. Use somente alunos fictícios nesta etapa. A autenticação adicional da supervisora fica para a etapa anterior ao uso de dados reais.

O botão **Cadastrar convite** autoriza a conta. Compartilhe o endereço do piloto com quem foi convidado. A própria pessoa solicita o código na página de entrada, e o Supabase envia o e-mail. A desativação bloqueia também as sessões do Ponto de Apoio que estiverem abertas.

Para conferir as permissões, use perfis de navegador separados. Entre como Mentor 1 e abra Ana Exemplo. Entre como Mentor 2 e tente abrir o mesmo endereço, que deve retornar 404. Pela conta da supervisora, transfira Ana para Mentor 2. Mentor 1 continua vendo sua própria ação em leitura. Mentor 2 recebe uma atribuição sem o histórico anterior. A supervisora vê os dois períodos.

## Publicar o piloto gratuitamente

Use **Render Hobby sem método de pagamento** com um serviço **Free** e mantenha a organização no **Supabase Free**. O Render pode suspender o serviço ou interromper novos builds ao atingir as cotas. Se o workspace do Render tiver um método de pagamento, há cobrança possível por excedentes de tráfego e de build. [Limites do Render Free](https://render.com/docs/free) · [Custos do Supabase](https://supabase.com/docs/guides/platform/cost-control)

1. No projeto existente do Supabase, abra **Connect** e copie a string do **Session pooler** na porta 5432. Substitua o marcador pela senha do banco. Se a senha tiver caracteres especiais, use a forma codificada para URL. Guarde a string para o painel do Render. [Conexões com o PostgreSQL do Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres)
2. Depois de publicar no GitHub o branch que contém `render.yaml`, abra o Render e selecione **New → Blueprint**. Conecte o repositório e esse branch. Escolha um workspace Hobby sem forma de pagamento e confira se a prévia mostra um único serviço web **Free** e nenhum disco pago.
3. Em `PILOT_DATABASE_URL`, preencha a string do **Session pooler**. Preencha também a URL e a chave publicável do Supabase em `PILOT_SUPABASE_URL` e `PILOT_SUPABASE_KEY`, além dos três e-mails iniciais. O Render gera a chave de sessão. O envio dos códigos continua no Supabase Auth, com o SMTP já configurado.
4. Abra o endereço HTTPS do Render como supervisora. O piloto cria as tabelas em um esquema dedicado chamado `ponto_apoio_pilot` e começa com Ana e Bruno, os alunos fictícios. Confira login e permissões, registre um follow-up e um Drop e verifique se o resumo mantém os registros após uma publicação manual da mesma versão. Compartilhe o link com a equipe depois desse teste.

O blueprint usa **Render Free**, PostgreSQL no Supabase e publicação automática desativada. O banco SQLite local e seus registros ficam no seu computador. Para que o piloto continue gratuito, use o endereço `onrender.com`, o pooler compartilhado e o remetente já configurado. [Publicação no Render](https://render.com/docs/deploy-flask) · [Plano Supabase Free](https://supabase.com/pricing)

## Acompanhamento e metas

Reinicie o piloto para criar as tabelas semanais na base existente. Na conta do mentor, abra **Acompanhamento** para registrar outreach, status, follow-up e documentação na semana atual. As atribuições encerradas e as semanas anteriores ficam em leitura. As ações fictícias do teste inicial de transferência continuam no histórico de exemplo. Os totais contam os follow-ups registrados no acompanhamento.

Na conta da supervisora, abra **Resumo semanal** para ver os totais da equipe e escolher um mentor. Em **Editar metas**, os valores passam a valer na semana atual e nas seguintes. O follow-up Padrão aparece na contagem geral de follow-ups e fica fora das três metas.
