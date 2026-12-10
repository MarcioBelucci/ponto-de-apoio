# Piloto do WhatsApp Web no Chrome

1. Extraia o ZIP do Ponto de Apoio e mantenha a pasta da extensão extraída em um local fixo.
2. No mesmo perfil do Chrome que você usará para o Ponto de Apoio, abra chrome://extensions e habilite o **Modo do desenvolvedor**.
3. Clique em **Carregar sem compactação** e selecione a pasta **extensao-whatsapp** que contém o arquivo **manifest.json**.
4. Inicie o Ponto de Apoio, abra 127.0.0.1:5000 no Chrome e atualize a página se ela já estiver aberta.
5. Em um outreach, clique em **Mais → Abrir no Web**. Após revisar a mensagem no WhatsApp, volte à aba do outreach. Repita para outro aluno e confira se a mesma aba do WhatsApp foi reutilizada.
6. Marque um aluno como enviado e teste **Mais → Abrir no WhatsApp Web para reenviar**. O envio continua manual no WhatsApp.

O primeiro clique abre uma aba do WhatsApp Web se ainda não houver uma no perfil. A extensão reaproveita uma aba existente e mantém a aba do outreach aberta. Sem a extensão, o Chrome abre o link em uma nova aba. Para encerrar o piloto, remova a extensão em chrome://extensions.
