# Colecciones y mercado NFT

## Tu colección

- En `/nft balance`, abre un grupo, elige **View details** y pulsa **Pin favorite**. Los seis favoritos más recientes se ordenan primero. Al fijar un séptimo se libera el lugar del más antiguo.
- `/nft profile` muestra una vista previa privada con estadísticas, insignias y tus cinco colecciones más numerosas. Usa `public:True` para compartirla y `public:False` para ocultarla. La visibilidad de la tienda se configura por separado.
- `/nft album show` indica qué plantillas de NovoPangea faltan y dónde buscarlas en DCORE o AtomicHub.
- `/nft gift` admite `message` y `surprise:True`. El destinatario recibe una tarjeta privada con el nombre del regalo oculto. Si Discord bloquea el mensaje, la entrega del NFT sigue siendo válida.

## Compras y precios

- Ejemplo de búsqueda combinada — `/nft market collection:novopangeaio token:WAX min_price:1 max_price:20 rarity:Rare max_age_days:7`. El plazo se cuenta desde la publicación del anuncio. También puedes buscar por `template`.
- Guarda hasta 30 alertas con `/nft store wish action:add kind:template target:12345`. Usa `kind:asset` para una pieza concreta. Consulta con `action:list` y elimina con `action:remove`. Activa los mensajes privados para recibir coincidencias de otros vendedores.
- `/nft info` grafica las últimas 30 ventas individuales confirmadas en DCORE, separadas por moneda. Las ventas en lote quedan fuera porque el recibo contiene el precio conjunto.
- En `/floor`, separa hasta cinco colecciones por comas y selecciona una moneda. El historial usa la última consulta válida de cada día UTC, hasta 30 días con datos. Hace falta observar dos días para medir una variación.

## Tiendas y lanzamientos

- Con permiso de gestión del servidor, usa `/nft store setup` con nombre, canal, descripción y portada. Elige `cover:lantern`, `cover:orbit` o una URL HTTPS en `banner`. En `products` separa por comas hasta cinco IDs de anuncios activos de la tienda. Usa los ID de activo.
- `/nft launch calendar month:2026-12` abre el mes del servidor. Cambia de página con `page`. Programa el aviso privado con `/nft launch remind launch_id:ID minutes:60`. Se admiten de 1 a 10 080 minutos de antelación y 0 para cancelar.

## Negociación e intercambio

- `/nft offer make` y `/nft offer counter` admiten `hours` de 1 a 168, con 24 por defecto. Los turnos alternan. Revisa el historial con `/nft offer list offer_id:ID` antes de aceptar o rechazar.
- Para intercambiar NFT depositados, usa `/nft offer trade member:@persona give:100,101 receive:200`. Cada parte aporta de uno a cinco activos. Revisa y confirma la propuesta. Los activos quedan disponibles mientras la otra parte decide.
- El destinatario abre `/nft offer respond trade_id:ID action:accept` y confirma tras revisar ambas listas. Cualquiera puede cancelar con `action:cancel`. Si el aviso privado falla, consulta `/nft offer list`.
- La transferencia se realiza en la custodia interna de DCORE, sin pago en tokens. Requiere MongoDB con transacciones. Si un activo cambia de propietario, queda protegido o deja de estar disponible, se revierte el intercambio completo.
