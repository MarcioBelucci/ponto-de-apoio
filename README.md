# Central de Outreaches MLP

Aplicação local para organizar alunos, criar outreaches e abrir mensagens personalizadas no WhatsApp.

## Primeira instalação

1. Instale o Python 3.11 ou mais recente, caso necessário.
2. Abra o PowerShell nesta pasta.
3. Execute:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

4. Feche o PowerShell.

## Como iniciar

Dê duplo clique em **Iniciar Ponto de Apoio.bat**. O navegador abrirá automaticamente; se não abrir, acesse `http://127.0.0.1:5000` manualmente. Mantenha a janela do sistema aberta enquanto o utiliza. Para encerrar, pressione `Ctrl+C` nessa janela ou feche-a.

Se aparecer uma mensagem sobre ambiente ou dependências ausentes, siga a primeira instalação acima. Se a porta 5000 estiver ocupada, verifique se o sistema já está aberto ou se outro programa está usando essa porta. Você pode criar um atalho para o arquivo na área de trabalho.

Os dados ficam no arquivo `data\outreaches.db`.

## Versão portátil para Windows

Extraia todo o ZIP e abra **Ponto de Apoio.exe**. Os dados ficam em `%LOCALAPPDATA%\Ponto de Apoio MLP`. O pacote inclui uma planilha fictícia e um atalho de restauração.

Para gerar o ZIP, instale o PyInstaller 6 no ambiente virtual do projeto e execute `powershell -NoProfile -File .\gerar-portatil.ps1`. O ZIP é gravado em `dist`.

## Backup e restauração

Na página **Backup**, baixe periodicamente uma cópia e guarde-a em local seguro, preferencialmente fora deste computador. O backup contém dados pessoais e histórico de contatos.

Para restaurar, feche o sistema e dê duplo clique em **Restaurar Backup.bat**. Selecione o arquivo de backup, confira o aviso e confirme. O assistente valida o arquivo e guarda uma cópia do banco atual na pasta `data`, com nome iniciado por `antes-da-restauracao-`. Depois, inicie o sistema e confira os dados. A restauração volta os dados ao momento da criação do backup; alterações posteriores não estarão nele. Se precisar voltar à cópia anterior, repita o processo escolhendo essa cópia.

O inicializador e o restaurador usam uma trava compartilhada para evitar acesso simultâneo ao banco. Feche uma operação antes de iniciar a outra. Essa proteção se aplica aos arquivos `Iniciar Ponto de Apoio.bat`, `python iniciar.py`, `python app.py` e `Restaurar Backup.bat`; servidores ou scripts próprios que acessem o banco precisam estar fechados durante a restauração.

## Como usar

- Em **Alunos → Importar planilha**, importe uma planilha `.xlsx` ou `.csv` com os nomes dos alunos e, opcionalmente, telefones e e-mails. Selecione as colunas na prévia. Para o WhatsApp, inclua o código do país; ele não é acrescentado nem verificado automaticamente. O sufixo decimal `.0` de números inteiros é removido. Linhas com contatos inválidos a importar são informadas e ignoradas. Por padrão, nomes já ativos são ignorados.
- Para CSV, salve o arquivo em UTF-8. O sistema reconhece vírgula, ponto e vírgula e tabulação; se necessário, escolha o separador na tela. Confira a prévia antes de confirmar.
- Para completar cadastros existentes, marque **Preencher telefones e e-mails em branco de alunos já cadastrados**. Confira as alterações propostas e confirme. A atualização exige uma correspondência única pelo nome completo e preserva os contatos já preenchidos.
- Após importar, confira as linhas ignoradas e seus motivos. O relatório pode ser baixado em CSV e fica acessível na sessão por até 24 horas.
- Preencha ou corrija o telefone e o e-mail de cada aluno na tela **Alunos** quando necessário.
- Crie um outreach e use `{nome}` onde a mensagem deve incluir o primeiro nome do aluno.
- Em um outreach, use **Abrir no WhatsApp Web**. Com a extensão do Chrome ativa, o botão reaproveita a aba do WhatsApp Web. Use **Mais ações → Abrir no WhatsApp Desktop** para abrir a conversa no aplicativo instalado no Windows. Confirme o envio no WhatsApp e então marque o aluno como enviado no sistema.
- Enquanto o outreach estiver **Em andamento**, alunos adicionados posteriormente serão incluídos nele automaticamente. Ao fim da semana, clique em **Encerrar outreach** para preservar sua lista de destinatários. Ao reabrir a campanha, os alunos ativos que faltavam na lista são incluídos automaticamente.
- Alunos arquivados permanecem no histórico dos outreaches, mas suas ações de envio e alteração de situação ficam desabilitadas até a reativação.
- Registre o follow-up na tela **Acompanhamento**. O painel **Metas da semana** mostra os alunos de cada meta e atualiza os totais conforme o tipo escolhido. Os registros antigos sem aluno identificado permanecem no total.

O sistema nunca envia mensagens sozinho.

Por padrão, a chave de sessão é gerada ao iniciar o sistema. Ao reiniciar, atualize as páginas abertas antes de enviar formulários. Para manter a sessão entre reinícios, configure a variável de ambiente `OUTREACHES_SECRET` com uma chave longa e aleatória, mantida em segredo.

## Testes

Com o ambiente virtual ativado e as dependências instaladas, execute antes de cada alteração:

```powershell
python -m unittest discover -s tests -v
```

Os testes usam um banco SQLite em memória e não alteram os dados locais.
