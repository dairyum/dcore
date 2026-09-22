# DTEMPEST — 100+ Ideas Frescas

Pasada completamente nueva, ángulos distintos a la anterior. A propósito son
líneas cortas — es una lista para reaccionar, no una especificación. Se
omite todo lo que ya está construido (tickets, marketplace de NFTs, welcome,
birthday, panel de changelog en el admin, paquete de dev-tools).

## 💰 Economía y Billetera
1. `/allowance` — el admin configura un pago automático recurrente a un usuario o rol
2. `/vault` — un sub-balance de ahorros excluido de tips/retiros hasta que se desbloquee
3. `/invoice` — solicitud formal de pago con fecha límite y líneas de detalle
4. ~~`/convert` — calculadora rápida token-a-token, sin el peso de gráfico/embed~~ ✅ Hecho — implementado como `/exchange` (token↔token y token↔moneda real: USD, EUR, monedas locales)
5. `/taxreport` — exportación anual de transacciones para contabilidad
6. `/loan` — préstamos entre usuarios con fecha límite, interés opcional y garantía retenida
7. `/subscription` — niveles de pago recurrente estilo creador de contenido entre usuarios
8. `/budget` — límite de gasto diario/semanal personal con alertas
9. `/savings_goal` — seguimiento de progreso hacia una meta de ahorro personal
10. `/portfolio_alert` — notifica cuando el valor total de tus holdings cruza un umbral
11. `/paylink` — genera un link de pago de un clic, compartible fuera de Discord
12. `/split_bill` — "yo pagué X, repártanlo entre N" — todos los demás ahora te deben
13. `/escrow` — retención tipo tercero neutral para una operación OTC entre dos usuarios
14. `/interest` — interés opcional sobre balance inactivo, pagado desde un pool dedicado
15. `/recurring_tip` — programa un tip para que se repita semanal/mensualmente

## 🎲 Juegos y Apuestas
16. `/rps @user <cantidad>` — piedra-papel-tijera con apuesta
17. `/higherlower <cantidad>` — juego de adivinar carta mayor/menor
18. `/lottery` — lotería con pool de todo el servidor, sorteo semanal programado
19. `/blackjack <cantidad>` — contra la casa, necesita diseño real de ventaja de casa
20. `/roulette <cantidad>` — contra la casa
21. `/wheel` — ruleta giratoria con premios configurables por el admin
22. `/race @user1 @user2...` — carrera multijugador simple con apuestas paralelas
23. `/fish` — minijuego de pesca idle, pequeño goteo pasivo de tokens con el tiempo
24. `/trivia_duel @user` — trivia cara a cara en vez de los drops abiertos de todo el servidor
25. `/scratch <cantidad>` — compra estilo rasca-y-gana de premio instantáneo

## ⛏️ Extensiones de Minería
26. `/mine_lottery` — sorteo bonus ocasional entre los mineros activos del día
27. `/mine_insurance` — paga una pequeña cuota para proteger tu racha si faltas un día
28. `/mine_equipment` — equipo con durabilidad que puede romperse y necesita reparación (sumidero de tokens)
29. `/mine_expedition` — una sesión de minería más larga, de mayor riesgo/recompensa
30. `/mine_pet` — una mascota que sube de nivel contigo y da un bonus pasivo

## 🖼️ NFTs
31. `/nft auction <asset_id> <duración>` — subasta cronometrada al mejor postor, vs. venta a precio fijo
32. `/nft bundle` — lista varios NFTs juntos como una sola compra
33. `/nft rent <asset_id> <duración>` — presta temporalmente los beneficios de un NFT sin venderlo
34. `/nft burn <asset_id>` — quémalo por una pequeña recompensa en tokens, sumidero deflacionario
35. `/nft showcase` — fija tu NFT favorito en tu tarjeta de `/rank`
36. `/nft craft` — combina varios NFTs para crear uno nuevo
37. `/nft wishlist <colección>` — recibe notificación en el momento que algo de ahí se liste
38. `/nft offer <asset_id> <cantidad> <token>` — propone un precio menor en vez de quitar y re-listar para negociar
39. `/nft leaderboard` — top de holders por cantidad, o top de colecciones por valor floor total
40. `/nft history <asset_id>` — precios de ventas pasadas de un asset

## 📈 Niveles y Social
41. `/clan` / `/guild` — equipos de todo el servidor con su propio leaderboard
42. `/title` — títulos personalizados desbloqueables junto a tu nombre, ligados a logros
43. `/mentor` — empareja a nuevos miembros con veteranos, y da seguimiento a la relación
44. `/kudos` — reconocimiento entre usuarios liviano y no financiero, distinto de `/vouch`
45. `/streak_freeze` — gasta tokens para proteger una racha de minería/chat de romperse
46. `/nickname_shop` — compra un color/efecto de nombre personalizado temporal
47. `/battlepass` — pase de temporada con recompensas por niveles, carriles gratis + premium
48. `/hall_of_fame` — muestra mensual auto-publicada de los mejores miembros de la comunidad
49. `/profile [@user]` — una tarjeta consolidada: nivel, tier de reputación, cantidad de NFTs, patrimonio neto
50. `/networth [@user]` — balance de tokens + valor de NFTs combinados en un número de "cuánto vales"
51. `/richest` — leaderboard de riqueza usando el cálculo de `/networth`, distinto de los de minería/nivel

## 🎫 Tickets y Soporte
52. ~~Calificación CSAT (1-5 estrellas) al cerrar un ticket~~ ✅ Hecho — encuesta por DM con botones de 1-5 estrellas al cerrar, `/ticket satisfaction` para ver el promedio
53. ~~Alerta de SLA — avisa al staff si un ticket queda sin responder tras cierto tiempo~~ ✅ Hecho — `/ticket sla <minutos>`, tarea en segundo plano que hace ping al staff
54. ~~Archivo buscable de transcripciones de tickets cerrados anteriores~~ ✅ Hecho — `/ticket search <texto o número>` busca en las transcripciones guardadas
55. `/faq` — búsqueda en FAQ potenciada por IA, sugerida antes de que alguien abra un ticket

## 🤖 IA
56. `/ask <pregunta>` — preguntas y respuestas de una sola vez, sin memoria de conversación (más ligero que `/chat`)
57. `/explaintx <hash>` — la IA explica una transacción blockchain en lenguaje simple
58. `/portfolio_advice` — comentario de IA sobre tus holdings (claramente etiquetado, no es asesoría financiera)
59. ~~`/caption <imagen>` — la IA describe una imagen subida~~ ✅ Hecho — `/caption` (OpenRouter + gpt-4o-mini, visión), con pregunta opcional sobre la imagen
60. `/transcribe` — transcribe un mensaje de voz a texto
61. `/sentiment <token>` — resumen de IA de noticias/sentimiento reciente
62. `/story` — juego colaborativo de construir una historia con IA en un canal, una línea por turno
63. Menú contextual de mensaje "Explica esto" — la IA explica un mensaje confuso a pedido
64. `/summarize [#canal] [cantidad]` — la IA resume los últimos N mensajes de un canal
65. `/translate <texto> [idioma]` — traducción rápida puntual, también como acción de menú contextual

## 🛠️ Administración / Configuración del Servidor
66. `/automod` — filtro configurable de spam/links/abuso de mayúsculas
67. `/auditlog setup` — canal de log centralizado para entradas/salidas/baneos/cambios de rol
68. `/backup_config` — exporta/importa toda la configuración del bot del servidor como un archivo
69. `/verify_gate` — requiere un captcha/reacción antes de que el servidor sea visible
70. ~~`/rolemenu` — roles auto-asignables vía botones o menú desplegable~~ ✅ Hecho — `/rolemenu` en el bot (create/addrole/removerole/post/list/delete) y también gestionable desde Server Settings en el dashboard
71. `/schedule_message` — el admin programa un mensaje para publicarse después
72. `/eventcalendar` — lista de eventos del servidor con botones de RSVP
73. `/autorole set <rol>` — auto-asigna un rol a todo el que se una (por defecto, no ganado)
74. `/remindme <tiempo> <texto>` — recordatorio personal programado, envía DM cuando llega la hora
75. `/poll <pregunta> <opción1> <opción2>...` — encuesta rápida por reacción/botón con resultados en vivo
76. `/announce <canal> <mensaje>` — publicador de anuncios en embed formateado, con rol de ping opcional
77. `/giveaway template save/load` — configuraciones de giveaway reutilizables en vez de escribir todo de nuevo

## 📊 Dashboard / Web
78. ~~Página pública de changelog en el sitio (lee la misma colección que `/changelog`)~~ ✅ Hecho — `/changelog` en el sitio (enlazado en el footer), lee la misma colección Mongo que el comando y el panel admin
79. Gráfico en vivo de tesorería/flujo de tokens para admins
80. Widget de leaderboard público embebible para sitios externos
81. Página pública de estadísticas por servidor, opcional (cantidad de miembros, actividad)
82. Centro de notificaciones dentro del dashboard, no solo DMs de Discord
83. Múltiples roles de admin en el dashboard con permisos granulares, no solo un dueño
84. Botones de exportar CSV en cada tabla de admin (tokens, airdrops, transacciones)
85. Indicador en vivo de "quién está en el dashboard ahora mismo" para admins

## 🔒 Seguridad y Anti-fraude
86. ~~`/report_scam` — cola de reportes de estafas enviados por usuarios para que los admins revisen~~ ✅ Hecho — `/report_scam` en Discord (con revisión del dueño del bot antes de publicarse) + página pública `/scammers` en el sitio
87. Alerta de anomalía ante patrones inusuales de retiros grandes
88. `/freeze_account` — congelamiento de emergencia por el admin para una cuenta comprometida
89. Lista blanca de direcciones de retiro — el admin pre-aprueba direcciones externas específicas
90. Confirmación de retiro en dos pasos vía un código de un solo uso enviado por DM

## 🔔 Notificaciones
91. Preferencia de confirmación de depósito por usuario (DM vs. canal vs. silencioso)
92. Resumen de menciones perdidas para cuando estuviste ausente
93. `/subscribe_updates` — rol opcional que recibe ping solo para entradas importantes del changelog

## 🌐 Multiplataforma (Telegram / Twitch / Reddit)
94. `/link_status` — un solo comando muestra cada plataforma vinculada de un vistazo
95. Integración de canjes de puntos de canal de Twitch → recompensa en tokens
96. Soporte de consultas inline de Telegram (`@bot consulta` en cualquier chat, no solo el del bot)
97. Tips por comando en comentarios de Reddit, correctamente reflejados al mismo balance
98. Leaderboard unificado multiplataforma (Discord + Telegram + Twitch combinados)

## 📈 Analítica y Reportes
99. `/mystats` — analítica de uso personal (comandos usados, funciones favoritas)
100. Dashboard de salud económica para admins (tasa de inflación, velocidad de los tokens)
101. Resumen semanal de actividad del servidor auto-publicado en embed
102. Análisis de cohortes de retención en el panel de admin

## 🎉 Diversión / Interacción / Temporada
103. Eventos festivos (skins de Halloween/Navidad y drops bonus) reutilizando la infraestructura de airdrop
104. ~~`/meme` — busca o genera un meme random de cripto~~ ✅ Hecho — `/meme [topic]`, genera con el mismo pipeline de Pollinations que `/imagine` (modelo flux, gratis)
105. `/fortune` — mensaje diario estilo galleta de la fortuna
106. `/caption_contest` — publica una imagen, los usuarios envían captions, la comunidad vota
107. `/wouldyourather` — juego rápido de interacción basado en reacciones

## 🔧 Extras de Dev-tools (nuevos, sin solaparse con el paquete existente)
108. `/calc` — calculadora básica
109. `/baseconvert` — convertidor binario/hexadecimal/decimal
110. `/lorem` — generador de lorem ipsum
111. `/screenshot <url>` — renderiza una captura de una página web
112. `/steam <perfil>` — búsqueda de perfil de Steam

## 🏛️ Gobernanza y Comunidad
113. `/suggest` — buzón de sugerencias con upvote/downvote, el admin puede marcar "implementado"
114. `/proposal` — encuesta comunitaria liviana específicamente para decisiones de rumbo del bot
115. `/changelog_subscribe` — rol que recibe ping automáticamente cuando cae una nueva entrada de changelog
116. `/community_fund` — pool de donaciones compartido, gastado vía votos enlazados de `/suggest`
