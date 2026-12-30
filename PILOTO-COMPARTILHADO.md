# Piloto compartilhado do Ponto de Apoio

Este manual cobre configuração, testes e publicação da branch `piloto-render`. Os fluxos de uso estão no [README](README.md#piloto-compartilhado).

O piloto usa Flask. Em execução local, a base padrão é `data/shared-pilot.sqlite3`. No Render, usa PostgreSQL no esquema `ponto_apoio_pilot`. Ao inicializar uma base vazia, cria uma supervisora, dois mentores e dois alunos de exemplo, um para cada mentor. O ambiente hospedado pode ter cadastros diferentes à medida que a equipe usa o sistema.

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
| `PILOT_SUPERVISOR_EMAIL` | E-mail da supervisora inicial |
| `PILOT_MENTOR_ONE_EMAIL` | E-mail do primeiro mentor inicial |
| `PILOT_MENTOR_TWO_EMAIL` | E-mail do segundo mentor inicial |
| `PILOT_DATABASE_URL` | Conexão PostgreSQL, obrigatória no Render |
| `PILOT_DATABASE` | Caminho opcional para o SQLite local |

Os três e-mails iniciais devem ser distintos. Em uma base já inicializada, a autorização e o perfil vêm da tabela `accounts` do piloto. As alterações nas variáveis de e-mail inicial valem para a criação de uma base vazia.

## Rodar localmente

Na pasta do projeto, crie o ambiente virtual e instale as dependências:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Configure as variáveis na mesma janela do PowerShell e substitua os valores de exemplo pelos dados do seu ambiente de teste:

```powershell
$env:PILOT_SUPABASE_URL = 'https://SEU-PROJETO.supabase.co'
$env:PILOT_SUPABASE_KEY = 'sb_publishable_SUA_CHAVE'
$env:PILOT_SECRET_KEY = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
$env:PILOT_SUPERVISOR_EMAIL = 'supervisora@example.org'
$env:PILOT_MENTOR_ONE_EMAIL = 'mentor1@example.org'
$env:PILOT_MENTOR_TWO_EMAIL = 'mentor2@example.org'
$env:PILOT_DATABASE_URL = ''
.\.venv\Scripts\python.exe -m flask --app ponto_apoio.pilot:create_pilot run --port 5001
```

Abra [o piloto local](http://localhost:5001) em um navegador que aceite cookies seguros em localhost. Use endereços com caixas acessíveis para receber os códigos de teste e cadastros fictícios de alunos. Em um serviço hospedado, use HTTPS e um servidor WSGI de produção.

O botão **Cadastrar convite** autoriza a conta. Compartilhe o endereço do piloto com quem foi convidado. A própria pessoa solicita o código na página de entrada, e o Supabase envia o e-mail. A desativação bloqueia também as sessões do Ponto de Apoio que estiverem abertas.

Para conferir as permissões, use perfis de navegador separados. Entre como Mentor 1 e abra Ana Exemplo. Entre como Mentor 2 e tente abrir o mesmo endereço, que deve retornar 404. Pela conta da supervisora, transfira Ana para Mentor 2. Mentor 1 continua vendo sua própria ação em leitura. Mentor 2 recebe uma atribuição sem o histórico anterior. A supervisora vê os dois períodos.

## Publicar o piloto gratuitamente

Use **Render Hobby sem método de pagamento** com um serviço **Free** e mantenha a organização no **Supabase Free**. O Render pode suspender o serviço ou interromper novos builds ao atingir as cotas. Se o workspace do Render tiver um método de pagamento, há cobrança possível por excedentes de tráfego e de build. [Limites do Render Free](https://render.com/docs/free) · [Custos do Supabase](https://supabase.com/docs/guides/platform/cost-control)

1. No projeto existente do Supabase, abra **Connect** e copie a string do **Session pooler** na porta 5432. Substitua o marcador pela senha do banco. Se a senha tiver caracteres especiais, use a forma codificada para URL. Guarde a string para o painel do Render. [Conexões com o PostgreSQL do Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres)
2. Depois de publicar no GitHub o branch que contém `render.yaml`, abra o Render e selecione **New → Blueprint**. Conecte o repositório e esse branch. Escolha um workspace Hobby sem forma de pagamento e confira se a prévia mostra um único serviço web **Free** e nenhum disco pago.
3. Em `PILOT_DATABASE_URL`, preencha a string do **Session pooler**. Preencha também a URL e a chave publicável do Supabase em `PILOT_SUPABASE_URL` e `PILOT_SUPABASE_KEY`, além dos três e-mails iniciais. O Render gera a chave de sessão. O envio dos códigos continua no Supabase Auth, com o SMTP já configurado.
4. Abra o endereço HTTPS do Render como supervisora. O piloto cria as tabelas em um esquema dedicado chamado `ponto_apoio_pilot` e começa com Ana e Bruno, os alunos fictícios. Confira login e permissões, registre um follow-up e um Drop e verifique se o resumo mantém os registros após uma publicação manual da mesma versão. Compartilhe o link com a equipe depois desse teste.

O blueprint em [render.yaml](render.yaml) usa **Render Free**, PostgreSQL no Supabase e publicação automática desativada. Depois de enviar a revisão da branch ao GitHub, publique pelo **Manual Deploy** no Render. Confira o commit em **Deploys** e a página `/entrar` usada na checagem de saúde. [Publicação no Render](https://render.com/docs/deploy-flask) · [Plano Supabase Free](https://supabase.com/pricing)

## Conferir uma publicação

1. Confira o login da supervisora e do mentor por código de e-mail.
2. Importe cadastros fictícios, confira o programa e a carteira de destino e verifique se a transferência preserva o histórico e as permissões de cada mentor.
3. Registre uma interação significativa e um Drop fictício. Confira o resumo por mentor e país, o histórico de Drops e o CSV filtrado como supervisora.
4. Verifique o histórico geral de Drops. Registros anteriores à migração mantêm a data; os filtros acadêmicos selecionam registros com período cadastrado.
5. Confira Acompanhamento e Resumo semanal em uma tela estreita, incluindo a rolagem da tabela e o retorno à lista com os filtros selecionados.

Na configuração de metas, os valores passam a valer na semana atual e nas seguintes. O follow-up **Padrão** aparece na contagem geral e fica fora das metas de **Personalizados**, **Convites** e **Parabéns**.

Para executar os testes automatizados, consulte [Testes no README](README.md#testes).
