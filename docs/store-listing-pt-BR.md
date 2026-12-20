# Store listing — Português (Brasil)

Draft for Julian to paste into App Store Connect (localization **Portuguese (Brazil)**) and the Play Console (**pt-BR** translation). Nothing here has been entered in either console.

Written from the app's public description (`web/public/llms.txt`) and the assistant-first positioning. Before pasting, check:

- **Products by platform:** the iOS build ships without *Ouro e Bitcoin* and *Futuros*, so the App Store text below doesn't mention them. The Play text mentions futures only as "conforme o país".
- **No promised returns:** neither text states a yield, a rate or "rendimento garantido". Keep it that way for Brazil.
- **Character limits:** counted in the tables below. Apple counts characters; Google counts characters too.

## App Store (iOS)

| Field | Limit | Text | Chars |
|---|---|---|---|
| Name | 30 | Confío: dólares com IA | 22 |
| Subtitle | 30 | Peça e pronto. | 14 |
| Keywords | 100 | dólar,dólar digital,carteira,pix,enviar dinheiro,remessa,ações dos EUA,assistente,IA,USDT | 89 |
| Promotional text | 170 | Escreva o que você precisa — enviar dinheiro para a família, comprar ações dos EUA, pagar um Pix — e o Confío prepara tudo. Você só confirma. | 141 |

**Description (≤ 4000):**

```
Confío é um assistente com IA para a sua vida financeira na América Latina. Você escreve o que precisa no chat e o Confío prepara: você revisa e confirma.

PEÇA E PRONTO
• "Manda 50 dólares para a minha mãe" — o Confío prepara o envio.
• "Quero comprar ações da Apple" — você vê o valor e confirma.
• "Paga este QR" — escaneie e pague.
Nada sai da sua conta sem a sua confirmação.

SEUS DÓLARES DIGITAIS, NO SEU NOME
• Uma carteira digital em dólares, não custodial: as chaves são suas, não do Confío.
• Coloque e retire dinheiro em reais pelo Pix, em uma conta no seu nome.
• Envie dólares para qualquer pessoa no Confío em segundos.

AÇÕES DOS EUA
• Compre e venda ações dos EUA tokenizadas a partir de pequenos valores, conforme a disponibilidade no seu país.

SEU DIA A DIA, NO MESMO CHAT
• Conecte, se quiser, o seu WhatsApp, e-mail ou agenda e peça resumos, respostas e lembretes.

SEGURANÇA
• Verificação de identidade e confirmação em cada operação.
• Você escolhe o que conectar e pode desconectar quando quiser.

O Confío não é um banco. A disponibilidade de cada produto depende do seu país. Operado por CONFÍO GLOBAL, S.A. (Panamá).

Termos: https://confio.lat/terms
Privacidade: https://confio.lat/privacy
```

## Google Play (Android)

| Field | Limit | Text | Chars |
|---|---|---|---|
| App name | 30 | Confío: dólares com IA | 22 |
| Short description | 80 | Peça no chat: envie dólares, pague Pix e compre ações dos EUA. Você confirma. | 77 |

**Full description (≤ 4000):** the App Store description above, with this paragraph added after "AÇÕES DOS EUA":

```
OURO, BITCOIN E FUTUROS
• Compre ouro e bitcoin digitais e opere futuros, conforme o seu país.
```

## What's new (both stores, first pt-BR release)

```
Agora o Confío fala português do Brasil: o app, as notificações e o assistente. Escolha o idioma em Perfil > Idioma.
```

## Screenshots

Following the screenshot rule, the Portuguese set should be made by **editing the existing Spanish captures** (swapping text, names and amounts), not by recapturing. That needs the pt-BR app strings, which are now in `apps/src/i18n/pt-BR.json`.
