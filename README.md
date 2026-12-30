# Ponto de Apoio

O Ponto de Apoio ajuda a equipe de mentoria da Springboard que atende alunos da BYU–Pathway Worldwide a organizar carteiras, registrar contatos e acompanhar metas e desistências.

| Versão | Onde usar | Dados e acesso |
| --- | --- | --- |
| **Piloto compartilhado** | [Abrir no Render](https://ponto-de-apoio-piloto.onrender.com/entrar) · branch `piloto-render` | PostgreSQL no ambiente hospedado, com convite e código por e-mail via Supabase Auth. A execução local do piloto também aceita SQLite. |
| **Aplicativo portátil** | Windows · branch `main` | SQLite no computador do mentor, com backup e restauração locais. |

As duas versões têm bases independentes. Para instalar, configurar ou publicar o piloto, consulte o [manual do piloto compartilhado](PILOTO-COMPARTILHADO.md).

## Piloto compartilhado

### Supervisora

1. Entre com seu e-mail cadastrado e o código recebido. Em **Carteira → Convidar mentor**, cadastre o nome e o e-mail de trabalho de cada mentor. Compartilhe o link de entrada com a equipe. O Supabase envia o código quando a pessoa solicita acesso na tela de entrada.
2. Em **Carteira → Importar planilha**, envie um **CSV ou XLSX** com títulos na primeira linha. No modo **Equipe**, indique as colunas **Nome do aluno**, **Mentor** e **País**. O nome do mentor deve estar em cada linha de seus alunos. Na etapa **Vincular mentores**, confirme qual conta corresponde a cada nome da planilha. No modo **Uma carteira**, escolha o **Mentor responsável** para todo o arquivo e indique **Nome do aluno** e **País**.
3. Na revisão, atribua **PC**, **C&D** ou **Sem grupo** na linha de cada aluno ou marque várias linhas e use **Programa para os selecionados → Aplicar programa**. Confira os totais por mentor e confirme. O resultado mostra as linhas ignoradas e permite baixar o CSV com os motivos. A importação preserva a atribuição dos alunos já cadastrados.
4. Na **Carteira**, consulte as fichas, transfira alunos, arquive ou reative atribuições e concilie duplicatas quando necessário. Ao transferir um aluno, a supervisora mantém a visão dos dois períodos. O mentor anterior conserva seu histórico em leitura e o novo mentor recebe uma atribuição na própria carteira.
5. Em **Resumo semanal**, escolha a semana e veja a equipe inteira ou um mentor. A tela mostra o realizado, a meta e o percentual de follow-up, além de interações significativas por mentor, equipe e país. As respostas **Significativa Moderada** e **Significativa de Impacto** contam uma vez por aluno na semana. O denominador inclui os alunos que estiveram na carteira durante a semana. A equipe conta uma transferência uma única vez. A tela também reúne avisos, links rápidos e outreaches recentes.
6. Em **Drops**, combine os filtros por mentor, país, motivo, ano, bloco e semana do bloco. O relatório resume os totais por país e motivo e exporta em CSV os registros filtrados. Registros anteriores à adoção do período acadêmico mantêm sua data original e aparecem no histórico geral.

### Mentores

1. Entre com o e-mail do convite e o código recebido. Abra **Carteira** para consultar os alunos sob sua responsabilidade. A ficha reúne contatos e histórico. Use **Alterar grupo em lote** para atualizar PC/C&D de vários alunos.
2. Em **Outreaches → Novo outreach**, informe título, mensagem e público (**Todos**, **PC** ou **C&D**). Use `{nome}` para inserir o primeiro nome do aluno. Campanhas abertas ajustam destinatários pendentes quando a carteira ou o grupo muda e preservam os registros de envio.
3. Revise a mensagem, abra o WhatsApp quando houver telefone cadastrado e envie por lá. Em seguida, escolha o tipo e clique em **Marcar enviado** na campanha ou na ficha do aluno. Na lista de destinatários, o status é atualizado sem recarregar a página. Encerre ou arquive a campanha para organizar o histórico.
4. Em **Acompanhamento**, use a busca e os filtros para registrar o tipo de outreach, o status da conversa, o follow-up e a documentação. O sistema salva as alterações na semana atual com retorno junto ao campo modificado. Ao voltar da ficha, a semana, os filtros e a página são preservados. Semanas anteriores e atribuições encerradas ficam em leitura.
5. Em **Drops → Registrar desistência**, selecione o aluno, uma data na semana da desistência, o **ano**, o **bloco de 1 a 6**, a **semana do bloco de −2 a 7** e o motivo. Confirme para encerrar a atribuição ativa e preservar o histórico.

O sistema nunca envia mensagens sozinho. Na interface do piloto, o cabeçalho claro, o destaque da seção ativa e o espaçamento entre painéis são comuns às telas. No celular, a tabela de acompanhamento rola dentro do próprio painel e mantém a coluna do aluno visível.

## Evolução do projeto

1. **Versão inicial:** cadastro e importação de alunos, campanhas com mensagens personalizadas, abertura do WhatsApp e registro de envios.
2. **Versão portátil:** execução no Windows, backup e restauração, busca, tratamento de duplicatas, acompanhamento, metas e Drops. A branch `main` também reúne cobertura por grupo, públicos PC/C&D e alterações de grupo em lote.
3. **Piloto da equipe:** login por convite, carteiras por mentor, transferência com histórico, metas da equipe, avisos, links de suporte, importação com revisão e campanhas compartilhadas conforme as permissões de cada perfil.
4. **Revisões após a demonstração:** importação da equipe em uma planilha, escolha de programa em lote nos dois modos, interações significativas por país e relatórios de Drops com período acadêmico.
5. **Melhorias de interface:** cabeçalho e navegação padronizados, painéis separados, rolagem móvel corrigida e reorganização do Acompanhamento e do Resumo semanal.

## Aplicativo portátil para Windows

As instruções a seguir valem para o aplicativo local. Para usar os recursos mais recentes dessa versão, consulte a branch `main`.

### Primeira instalação

1. Instale o Python 3.11 ou mais recente, caso necessário.
2. Abra o PowerShell nesta pasta.
3. Execute:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

4. Feche o PowerShell.

### Como iniciar

Dê duplo clique em **Iniciar Ponto de Apoio.bat**. O navegador abrirá automaticamente; se não abrir, acesse `http://127.0.0.1:5000` manualmente. Mantenha a janela do sistema aberta enquanto o utiliza. Para encerrar, pressione `Ctrl+C` nessa janela ou feche-a.

Se aparecer uma mensagem sobre ambiente ou dependências ausentes, siga a primeira instalação acima. Se a porta 5000 estiver ocupada, verifique se o sistema já está aberto ou se outro programa está usando essa porta. Você pode criar um atalho para o arquivo na área de trabalho.

Os dados ficam no arquivo `data\outreaches.db`.

### Pacote portátil

Extraia todo o ZIP e abra **Ponto de Apoio.exe**. Os dados ficam em `%LOCALAPPDATA%\Ponto de Apoio MLP`. O pacote inclui uma planilha fictícia e um atalho de restauração.

Para gerar o ZIP, instale o PyInstaller 6 no ambiente virtual do projeto e execute `powershell -NoProfile -File .\gerar-portatil.ps1`. O ZIP é gravado em `dist`.

### Backup e restauração

Na página **Backup**, baixe periodicamente uma cópia e guarde-a em local seguro, preferencialmente fora deste computador. O backup contém dados pessoais e histórico de contatos.

Para restaurar, feche o sistema e dê duplo clique em **Restaurar Backup.bat**. Selecione o arquivo de backup, confira o aviso e confirme. O assistente valida o arquivo e guarda uma cópia do banco atual na pasta `data`, com nome iniciado por `antes-da-restauracao-`. Depois, inicie o sistema e confira os dados. A restauração volta os dados ao momento da criação do backup; alterações posteriores não estarão nele. Se precisar voltar à cópia anterior, repita o processo escolhendo essa cópia.

O inicializador e o restaurador usam uma trava compartilhada para evitar acesso simultâneo ao banco. Feche uma operação antes de iniciar a outra. Essa proteção se aplica aos arquivos `Iniciar Ponto de Apoio.bat`, `python iniciar.py`, `python app.py` e `Restaurar Backup.bat`; servidores ou scripts próprios que acessem o banco precisam estar fechados durante a restauração.

### Como usar

- Importe uma planilha `.xlsx` ou `.csv` com os nomes dos alunos e, opcionalmente, telefones e e-mails. Selecione as colunas na prévia. Para o WhatsApp, inclua o código do país; ele não é acrescentado nem verificado automaticamente. O sufixo decimal `.0` de números inteiros é removido. Linhas com contatos inválidos a importar são informadas e ignoradas. Por padrão, nomes já ativos são ignorados.
- Para CSV, salve o arquivo em UTF-8. O sistema reconhece vírgula, ponto e vírgula e tabulação; se necessário, escolha o separador na tela. Confira a prévia antes de confirmar.
- Para completar cadastros existentes, marque **Preencher telefones e e-mails em branco de alunos já cadastrados**. Confira as alterações propostas e confirme. A atualização exige uma correspondência única pelo nome completo e preserva os contatos já preenchidos.
- Após importar, confira as linhas ignoradas e seus motivos. O relatório pode ser baixado em CSV e fica acessível na sessão por até 24 horas.
- Preencha ou corrija o telefone e o e-mail de cada aluno na tela **Alunos** quando necessário.
- Crie um outreach e use `{nome}` onde a mensagem deve incluir o primeiro nome do aluno.
- Em um outreach, use **Abrir no WhatsApp Web**. Com a extensão do Chrome ativa, o botão reaproveita a aba do WhatsApp Web. Use **Mais → Abrir no WhatsApp Desktop** para abrir a conversa no aplicativo instalado no Windows. Confirme o envio no WhatsApp e então marque o aluno como enviado no sistema.
- Enquanto o outreach estiver **Em andamento**, alunos adicionados posteriormente serão incluídos nele automaticamente. Ao fim da semana, clique em **Encerrar outreach** para preservar sua lista de destinatários.
- Alunos arquivados permanecem no histórico dos outreaches, mas suas ações de envio e alteração de situação ficam desabilitadas até a reativação.
- Registre o follow-up na tela **Acompanhamento**. O painel **Metas da semana** mostra os alunos de cada meta e atualiza os totais conforme o tipo escolhido. Os registros antigos sem aluno identificado permanecem no total.

O sistema nunca envia mensagens sozinho.

Por padrão, a chave de sessão é gerada ao iniciar o sistema. Ao reiniciar, atualize as páginas abertas antes de enviar formulários. Para manter a sessão entre reinícios, configure a variável de ambiente `OUTREACHES_SECRET` com uma chave longa e aleatória, mantida em segredo.

## Testes

Com o ambiente virtual ativado e as dependências instaladas, execute antes de cada alteração:

```powershell
python -m unittest discover -s tests -v
```

Os testes usam bancos SQLite em memória ou temporários, conforme o módulo. A suíte do piloto usa autenticação simulada e bases isoladas.
