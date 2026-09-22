# DTEMPEST Dashboard — Roadmap de Ideas & Nuevas Páginas

---

## ESTADO ACTUAL

### Páginas existentes
| Página | Ruta | Descripción |
|--------|------|-------------|
| Home | `/` | Landing page con features, stats, redes |
| Dashboard | `/dashboard` | Perfil personal, balances, portfolio, mining, txs recientes |
| Mining | `/mining` | Stats globales de mining, gráficos 30d, upgrades, top miners |
| Leaderboards | `/leaderboards` | Rankings: miners, level, streaks, tippers, wealth |
| Explore | `/explore` | Block explorer, TX explorer, búsqueda |
| Tokens | `/tokens` | Lista de tokens, redes, info de chains |
| Commands | `/commands` | Lista de comandos por categoría |
| Support | `/support` | Info de soporte |
| Login | `/login` | Auth con Discord OAuth |
| Verify | `/verify/:token` | Verificación de identidad |

### Stack
- **Frontend:** React + Vite + React Router + Chart.js + react-chartjs-2
- **Backend:** Flask (dashboard/app.py) sirviendo SSR del `dist/` + API REST
- **Auth:** Discord OAuth2 → sesión Flask → cookie httpOnly
- **DB:** MongoDB (colecciones: wallets, mining, transactions, tokens, etc.)
- **APIs existentes:** `/api/stats`, `/api/prices`, `/api/mining`, `/api/commands`, `/api/leaderboards`, `/api/tokens`, `/api/explore/*`, `/api/user/dashboard`, `/api/verify/*`, `/api/me`

---

## NUEVAS PÁGINAS & FUNCIONALIDADES

---

### 1. 🎮 GAME CENTER — `/games`

**Propósito:** Hub central para todos los juegos del bot (casino, PVP, minijuegos).

**Secciones:**
- **Casino Games** — Cards visuales para cada juego activo
  - Coinflip, Slots, Dice, Roulette, Blackjack, Crash, High-Low, Scratch, Wheel
  - Cada card muestra: nombre, emoji, min bet, max payout, jugadores activos
  - Click → abre panel del juego con reglas y stats
- **PvP Arena** — Duelos activos, retos pendientes, resultado reciente
  - `/duel`, `/rps`, `/rob`, `/bounty` — estado en tiempo real
  - Botón "Challenge" que genera comando copiable
- **Minijuegos** — Trivia, Memory, Type Race, Math, Unscramble
  - Leaderboard de cada minijuego
  - Records del servidor

**APIs nuevas:**
- `GET /api/games/stats` — Stats globales de juegos (total bets, biggest win, house edge)
- `GET /api/games/active` — Juegos/partidas activas ahora
- `GET /api/games/history?user_id=&game=&limit=50` — Historial por usuario/juego

**Componentes:**
- `GameCard` — Card con emoji, nombre, payout range, jugadores
- `GameStatsBar` — Mini stats de cada juego (wins, losses, volume)
- `ActiveMatchesList` — Partidas en progreso

---

### 2. 📈 MARKET & TRADING — `/market`

**Propósito:** Mercado simulado de tokens del bot con charts de precio.

**Secciones:**
- **Price Board** — Tabla de precios live con 24h change, volume, market cap simulado
  - Sparkline por token (mini gráfico 7d)
  - Ordenar por: price, change, volume, holders
- **Trading Panel** (requiere login) — Compra/venta simulada
  - Input de amount, preview de slippage
  - Order book simplificado (compras/ventas pendientes)
- **Tu Portfolio** — Reutiliza datos de `/api/user/dashboard` con enfoque trading
  - P&L (profit & loss) por token
  - Precio de compra promedio vs precio actual
  - % ganancia/pérdida por token
- **Pump Events** — Eventos activos de pump del server
  - Historial de pumps
  - Tokens más pumped

**APIs nuevas:**
- `GET /api/market/prices` (ya existe `/api/prices`, expandir con volume, market_cap)
- `GET /api/market/history?symbol=&days=30` — Historial de precio por token
- `GET /api/market/orderbook?symbol=` — Order book simulado
- `GET /api/market/trades?symbol=&limit=50` — Trades recientes

**Componentes:**
- `PriceTable` — Tabla de precios con sorting y sparklines
- `TradingForm` — Formulario buy/sell
- `PnlChart` — Gráfico de ganancia/pérdida del portfolio
- `PumpBanner` — Banner si hay pump activo

---

### 3. 🗡️ RPG & ADVENTURES — `/rpg`

**Propósito:** Mundo RPG del bot: aventuras, dungeons, bosses, mascotas.

**Secciones:**
- **World Map** — Mapa visual de las zonas de DTEMPEST
  - Pueblo, Bosque, Montaña, Volcán, Océano, Cielo, Inframundo
  - Cada zona muestra: nivel requerido, enemigos, recursos, descubrimientos
  - Click en zona → detalle de la zona
- **Dungeon Progress** (requiere login) — Tu progreso en dungeons
  - Nivel actual, enemigo actual, HP bar
  - Historial de runs: victorias, derrotas, mejor racha
  - Leaderboard de dungeon por nivel
- **Boss Raid** — Boss actual del server
  - HP bar animada, timer, participantes
  - Historial de bosses derrotados
- **Pet Collection** (requiere login) — Tus mascotas
  - Grid de mascotas con stats, nivel, bonus
  - Comparador de mascotas
- **Inventory** — Items, equipamiento, consumibles
  - Drag & drop para equipar ( futuristic)
  - Crafting recipes disponibles

**APIs nuevas:**
- `GET /api/rpg/map` — Zonas del mapa con metadata
- `GET /api/rpg/dungeon?user_id=` — Progreso de dungeon
- `GET /api/rpg/boss` — Boss activo + historial
- `GET /api/rpg/pets?user_id=` — Mascotas del usuario
- `GET /api/rpg/inventory?user_id=` — Inventario + items equipados
- `GET /api/rpg/leaderboard?tab=dungeon|pets|boss` — Leaderboards RPG

**Componentes:**
- `WorldMap` — SVG/canvas interactivo del mapa
- `ZoneCard` — Card de zona con nivel y loot
- `DungeonFloor` — Visualización del nivel actual del dungeon
- `BossHPBar` — Barra de HP del boss con timer
- `PetCard` — Card de mascota con stats y bonus
- `ItemSlot` — Slot de inventario con tooltip

---

### 4. 👥 SOCIAL & COMMUNITY — `/community`

**Propósito:** Clanes, parejas, actividad social, eventos.

**Secciones:**
- **Clan Board** — Lista de clanes con ranking
  - Miembros, cofre total, wars ganadas
  - Search & filter
  - Detalle de clan (si eres miembro): cofre, membresías, wars activas
- **Clan Wars** — Guerras activas
  - Progreso en tiempo real, timer
  - Historial de wars
- **Marriage Board** — Parejas del server
  - Muro de parejas, bonus activos
  - Historial de matrimonios/divorcios
- **Hot Potato** — Partidas activas de hot potato
  - Timer, jugadores, pot
- **Event Calendar** — Próximos eventos: x2 mining, drop party, boss raid, airdrop
  - Countdown a cada evento
  - Notificaciones (future)

**APIs nuevas:**
- `GET /api/community/clans` — Lista de clanes + ranking
- `GET /api/community/clan/:id` — Detalle de clan
- `GET /api/community/wars` — Wars activas + historial
- `GET /api/community/marriages` — Parejas
- `GET /api/community/events` — Calendario de eventos

**Componentes:**
- `ClanCard` — Card de clan con emblema, miembros, cofre
- `WarProgressBar` — Barra de progreso de guerra
- `WeddingCard` — Card de pareja con bonus
- `EventCountdown` — Timer hasta evento

---

### 5. 🏆 ACHIEVEMENTS & PROFILE — `/profile/:user_id`

**Propósito:** Perfil extendido con achievements, stats completas, badges.

**Secciones:**
- **Profile Header** — Avatar, nombre, rango, nivel, XP bar, badges
  - NFT Verified badge, Rank badge, Streak badge, etc.
- **Stats Grid** — Grid completo de estadísticas
  - Mining: bloques, ganancias, streak, upgrades
  - Trading: volumen, P&L, trades
  - Games: win rate, mejor ganancia, racha
  - Social: tips enviados, recibidos, clanes
- **Achievements** — Grid de logros desbloqueados/bloqueados
  - Categorías: Mining, Trading, Social, Gaming, RPG
  - Cada achievement: ícono, nombre, descripción, fecha de unlock
- **Activity Feed** — Timeline de actividad reciente
  - Mine, tip, trade, game, level up, achievement
  - Filtros por tipo
- **Card Preview** — Cómo se ve la `/card` del usuario en Discord

**APIs nuevas:**
- `GET /api/profile/:user_id` — Perfil completo con achievements
- `GET /api/profile/:user_id/activity?limit=50` — Feed de actividad
- `GET /api/achievements` — Lista global de achievements
- `GET /api/achievements/:user_id` — Achievements del usuario

**Componentes:**
- `ProfileHeader` — Avatar + badges + stats
- `AchievementGrid` — Grid de logros con lock/unlock
- `ActivityTimeline` — Feed de actividad con íconos por tipo
- `StatGrid` — Grid responsivo de stat cards

---

### 6. 📊 ANALYTICS — `/analytics`

**Propósito:** Datos profundos para power users y admins.

**Secciones:**
- **Economy Dashboard** — Flujo de tokens en el ecosistema
  - Tokens en circulación vs tokens en bot wallet
  - Inflation rate (tokens creados por mining/faucet/vote)
  - Distribución de riqueza (Gini coefficient, percentiles)
- **User Analytics** (requiere login) — Tus métricas personales
  - Gráfico de balance en el tiempo (30d, 90d, 1y)
  - Breakdown de ingresos: mining, tips, faucet, vote, games, events
  - Breakdown de gastos: tips, upgrades, games, boosts
  - Proyección de earnings basada en tendencia
- **Command Analytics** — Uso de comandos
  - Ya existe `/api/commands`, expandir con más granularidad
  - Heatmap de uso por hora del día
  - Tendencias semanales/mensuales
- **Admin Panel** (solo admins del server)
  - Bot wallet balances
  - Server mining config
  - User management (lookup, bans, adjust balances)
  - Airdrop management

**APIs nuevas:**
- `GET /api/analytics/economy` — Datos macro de la economía
- `GET /api/analytics/user/:user_id?days=30` — Analytics personales
- `GET /api/analytics/heatmap?command=mine` — Heatmap de uso
- `GET /api/admin/bot-wallet` — Bot wallet (admin only)
- `GET /api/admin/users?search=&page=1` — User management (admin only)

**Componentes:**
- `EconomyOverview` — KPIs macro de la economía
- `BalanceTimeline` — Gráfico de balance en el tiempo
- `IncomeExpenseChart` — Gráfico de ingresos vs gastos
- `CommandHeatmap` — Heatmap de actividad por hora
- `AdminUserTable` — Tabla de búsqueda de usuarios

---

### 7. 🎪 EVENTOS & AIRDROPS — `/events`

**Propósito:** Hub de eventos activos, airdrops, drop parties.

**Secciones:**
- **Active Events** — x2 mining, x2 tips, boss raids, drop parties
  - Timer, descripción, participantes
  - Botón "Join" si aplica
- **Airdrops** — Airdrops activos con progreso
  - Cantidad total, reclamada, restante
  - Participantes, countdown
- **Drop Party** — Drops activos en canales
  - Visual de drops cayendo (animación)
  - Historial de drop parties
- **Rain History** — Historial de rains en el server
  - Quién hizo rain, cuánto, a quiénes
- **Event Calendar** — Próximos eventos programados
  - Alta demanda: countdown a cada evento

**APIs nuevas:**
- `GET /api/events/active` — Eventos activos ahora
- `GET /api/events/upcoming` — Próximos eventos
- `GET /api/events/airdrops` — Airdrops activos + historial
- `GET /api/events/rains?limit=50` — Historial de rains

**Componentes:**
- `EventCard` — Card de evento con timer y participantes
- `AirdropProgress` — Barra de progreso de airdrop
- `DropAnimation` — Animación visual de drops (css)
- `RainHistoryList` — Lista de rains recientes

---

### 8. 🎨 AI & CREATIVITY — `/ai`

**Propósito:** Hub de herramientas AI del bot.

**Secciones:**
- **Image Gallery** — Galería de imágenes generadas por la comunidad
  - Grid de imágenes recientes con prompt + modelo
  - Filtros por modelo (flux, zimage, kontext)
  - Click → vista full con prompt, modelo, fecha
- **AI Chat Stats** — Estadísticas de uso del chat AI
  - Mensajes totales, usuarios activos, modelo más usado
  - Trend de uso en el tiempo
- **Model Showcase** — Info de cada modelo de imagen
  - Ejemplos generados, specs, free vs paid
  - Comparador side-by-side de modelos

**APIs nuevas:**
- `GET /api/ai/gallery?model=&limit=50` — Galería de imágenes
- `GET /api/ai/stats` — Stats de uso de AI
- `GET /api/ai/models` — Info de modelos disponibles

**Componentes:**
- `ImageGrid` — Masonry grid de imágenes
- `ImageModal` — Modal con detalle de imagen
- `ModelComparisonCard` — Card comparativa de modelos

---

### 9. ⚙️ SETTINGS — `/settings`

**Propósito:** Configuración del usuario para el dashboard.

**Secciones:**
- **Profile Settings** — Nombre mostrado, tema (dark/light), idioma
- **Notification Preferences** — Qué notificaciones recibir
  - Mining ready, streak about to break, boss spawn, events, tips recibidos
  - Canal de notificación: DM, canal del server, web push (future)
- **Wallet Preferences** — Token favorito, moneda de display (USD/EUR)
- **Privacy** — Ocultar balance, ocultar streak, perfil privado
- **Danger Zone** — Desvincular cuenta, reset de datos

**APIs nuevas:**
- `GET /api/settings` — Settings del usuario
- `PUT /api/settings` — Actualizar settings
- `DELETE /api/settings` — Reset/eliminar datos

**Componentes:**
- `SettingsSection` — Sección con título y controles
- `ToggleSwitch` — Switch para notificaciones
- `TokenSelector` — Dropdown de token favorito

---

### 10. 🔔 NOTIFICATIONS — `/notifications`

**Propósito:** Centro de notificaciones en tiempo real.

**Secciones:**
- **Notification Feed** — Lista de notificaciones
  - Mining cooldown listo, streak a punto de romperse, level up
  - Tips recibidos, eventos nuevos, boss spawn
  - Marcar como leído, marcar todas como leídas
- **Notification Badge** — Badge en navbar con count de no leídas
- **Notification Toast** — Toast popup en esquina para notificaciones live

**APIs nuevas:**
- `GET /api/notifications?unread=true&limit=50` — Notificaciones
- `PUT /api/notifications/:id/read` — Marcar como leído
- `PUT /api/notifications/read-all` — Marcar todas como leídas
- `GET /api/notifications/count` — Count de no leídas (para badge)

**Componentes:**
- `NotificationBadge` — Badge con número
- `NotificationList` — Lista de notificaciones
- `Toast` — Popup de notificación en vivo

---

## MEJORAS A PÁGINAS EXISTENTES

### Home (`/`)
- [ ] Animated counter para stats (total users, total blocks, total txs)
- [ ] "Live" indicator con última actividad del bot
- [ ] Testimonials / quotes de usuarios
- [ ] Changelog section (últimos 5 cambios)
- [ ] FAQ section

### Dashboard (`/dashboard`)
- [ ] Income/expense breakdown pie chart (de dónde viene tu balance)
- [ ] Mining cooldown timer visual (cuánto falta para el próximo mine)
- [ ] Quick action buttons: Copy deposit address, Vote link, Mine command
- [ ] Achievement progress bar (cuántos logros desbloqueados)
- [ ] Streak health indicator (días hasta perder streak)
- [ ] Boost active indicator (si hay boost activo, timer restante)

### Mining (`/mining`)
- [ ] Hash rate simulation animado (bloques por hora)
- [ ] Mining activity heatmap (qué horas se minea más)
- [ ] Network difficulty indicator (cómo cambia el multiplicador)
- [ ] Luck events counter (cuántos lucky drops en el server)
- [ ] Overclock events log (últimos overclocks)

### Leaderboards (`/leaderboards`)
- [ ] Tu posición destacada en cada tabla (scroll to your rank)
- [ ] Animación de subida/bajada de ranking (flechas verdes/rojas)
- [ ] Historial de movimientos ( quién subió/bajó esta semana)
- [ ] Tab de "Games" (top winners por juego)
- [ ] Tab de "Richest" con trend de wealth en el tiempo

### Explore (`/explore`)
- [ ] Block visualization animado (chain de bloques conectados visualmente)
- [ ] Live feed (actualización automática cada 10s de nuevos bloques/txs)
- [ ] Address page (todas las txs de un user_id)
- [ ] Stats de red: block time promedio, TPS, gas used

### Tokens (`/tokens`)
- [ ] Price charts por token (7d, 30d, 1y)
- [ ] Token comparison tool (side by side)
- [ ] Volume chart por token
- [ ] "Recently added" badge para tokens nuevos

### Commands (`/commands`)
- [ ] Search/filter de comandos
- [ ] Uso real de cada comando (cuántas veces se ha usado)
- [ ] Copy command button (copia el ejemplo al clipboard)
- [ ] Categorías expandibles/colapsables

---

## MEJORAS DE INFRAESTRUCTURA

### Backend (Flask)
- [ ] WebSocket para live updates (nuevo bloque, nuevo tip, boss HP)
- [ ] Rate limiting en APIs públicas
- [ ] Caching con Redis para queries pesadas (leaderboards, analytics)
- [ ] API versioning (`/api/v2/`)
- [ ] Health check endpoint (`/api/health`)
- [ ] CORS más estricto en producción

### Frontend (React)
- [ ] Dark/Light theme toggle
- [ ] Responsive mobile improvements (cards stacking, tables scroll)
- [ ] Skeleton loading states en vez de "Loading..."
- [ ] Error boundaries por página
- [ ] Service worker para PWA (installable como app)
- [ ] Animaciones de transición entre páginas (framer-motion)
- [ ] Internacionalización (es/en) con i18n
- [ ] Command palette (Ctrl+K) para navegación rápida

### Nuevas colecciones MongoDB
- [ ] `games` — Stats de juegos por usuario
- [ ] `achievements` — Logros desbloqueados por usuario
- [ ] `clans` — Datos de clanes y membresías
- [ ] `pets` — Mascotas capturadas
- [ ] `inventory` — Items y equipamiento
- [ ] `notifications` — Notificaciones pendientes
- [ ] `user_settings` — Preferencias del dashboard
- [ ] `events` — Eventos programados y activos
- [ ] `market_history` — Historial de precios simulados
- [ ] `rpg_progress` — Progreso RPG, dungeon, exploración

---

## PRIORIZACIÓN

### Fase 1 — Alto impacto, datos ya disponibles (1-2 semanas)
1. **Analytics `/analytics`** — Datos ya existen, solo queries nuevas
2. **Profile `/profile/:user_id`** — Aggregation de datos existentes
3. **Settings `/settings`** — Nueva colección simple
4. **Mejoras a Dashboard** — Cooldown timer, quick actions
5. **Notifications badge** — Basado en `ready_notification_sent` existente

### Fase 2 — Nuevos datos, complejidad media (2-4 semanas)
6. **Game Center `/games`** — Requiere collection `games`
7. **Events & Airdrops `/events`** — Requiere collection `events`
8. **Market `/market`** — Requiere collection `market_history`
9. **AI Gallery `/ai`** — Requiere guardar imágenes generadas
10. **Mejoras a Leaderboards** — Tu posición, trend arrows

### Fase 3 — Sistemas nuevos, complejidad alta (4-8 semanas)
11. **RPG & Adventures `/rpg`** — Requiere sistema RPG completo en el bot
12. **Community `/community`** — Requiere sistema de clanes en el bot
13. **Live WebSockets** — Infraestructura de real-time
14. **PWA + Mobile optimizations**
15. **i18n (es/en)**

### Fase 4 — Polish & Advanced (8+ semanas)
16. **Admin Panel** en `/analytics`
17. **Command palette** (Ctrl+K)
18. **Block visualization animado** en Explore
19. **Framer Motion** transiciones entre páginas
20. **Custom themes** por usuario

---

## DISEÑO VISUAL GUIDELINES

### Paleta actual
- Background: `#0a1628` (dark navy)
- Borders: `#1a2744` / `#00d4ff50` (glow cyan)
- Primary: `var(--cyan)` = `#00d4ff`
- Secondary: `var(--magenta)` = `#ff00aa`
- Success: `var(--emerald)` = `#00ff88`
- Warning: `var(--gold)` = `#ffd700`
- Danger: `var(--red)` = `#ff3355`
- Text primary: `var(--text-primary)`
- Text dim: `var(--text-dim)` = `#6b82a6`
- Font mono: JetBrains Mono
- Font display: Rajdhani / Orbitron

### Nuevas páginas deben seguir
- Mismo dark theme cyberpunk
- Panel con `className="panel"` + `panel-title`
- Stats con `StatCard` component existente
- Secciones con `section-header` + `section-icon` + `section-title` + `section-desc`
- Gráficos con Chart.js + react-chartjs-2
- Responsive: `grid-2` / `grid-3` / `stats-row`
- Animaciones: scanlines, glow, hover scale en cards
