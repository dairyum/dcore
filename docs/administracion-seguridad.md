# Administración y seguridad

## Moderación

- `/antiraid status` calcula el riesgo al consultar. La proporción de entradas frente al umbral suma hasta 70 puntos. Cada cuenta de menos de 24 horas añade 10 puntos hasta un máximo de 30. Un bloqueo activo o pendiente de recuperación eleva el indicador a 100. El nivel medio comienza en 35 y el alto en 70. El cálculo usa entradas observadas desde el último arranque y conserva las reglas de bloqueo existentes.
- `/scamguard check url:example.org` examina el dominio localmente. Detecta señales como acortadores, caracteres invisibles, dominios internacionalizados o un nombre de usuario antes de la arroba. No sigue redirecciones ni garantiza que el destino sea seguro. Con la protección habilitada, las sospechas se avisan en el canal configurado, como máximo una vez cada 30 segundos por servidor. El borrado automático sigue reservado a coincidencias de lista bloqueada.
- `/scamguard false_positive` con enlace registra dominio, señales, administrador y fecha en el servidor. Sin enlace muestra los diez registros recientes. La revisión no permite quitar un dominio de la lista global.
- `/security history` entrega de forma privada las últimas 20 operaciones personales registradas, incluidas compras, ventas e intercambios NFT. Con `server:True`, los administradores ven los eventos de moderación y cambios de configuración auditados de su servidor. El resumen omite valores de configuración y direcciones.

## Soporte

1. El titular busca su referencia en `/ticket receipts`. El listado incluye hasta cinco recibos de cartera y cinco compras NFT. Los recibos pendientes también se pueden vincular.
2. Con `/ticket operation reference:ID` comparte el detalle de la operación en un ticket nuevo o enlaza la referencia al ticket abierto. Se verifica la titularidad y se conserva una vinculación previa.
3. Al tomar o asignar el ticket desde Discord, el moderador que efectúa la acción recibe un resumen privado. El nuevo responsable puede usar `/ticket summary` para actualizarlo y consultar el estado del recibo. El resumen extrae el motivo, mensajes recientes, la última pregunta y el estado de respuesta de hasta 100 mensajes. Requiere acceso al historial. No se envía la conversación a servicios de IA.
4. `/ticket reply` muestra las plantillas de la incidencia. Para previsualizar una, usa por ejemplo `category:withdraw template:pending`. Añade `publish:True` para enviarla. También existen las categorías `deposit`, `nft` y `general`.

## Redes y comunidad

- `/health networks` mide las respuestas de 15 proveedores de red con consultas de lectura. Se reutiliza cada muestra durante 60 segundos. Desde 2 segundos la respuesta se marca como lenta y el tiempo de espera es de 6 segundos. Un error del proveedor por sí solo no determina si la cadena está detenida.
- `/server_stats compare days:7` compara los dos últimos periodos completos en UTC. Admite de 1 a 30 días. Muestra mensajes, autores únicos, entradas, salidas y crecimiento neto. Cada tasa de retención usa la proporción de autores del periodo inmediatamente anterior que volvieron a escribir. Para mostrar ambas tasas se necesitan tres periodos observados. Los días incompletos pueden tener recuentos parciales. Los contadores diarios por autor expiran a los 95 días y no incluyen texto.
- `/rolemenu preview menu_number:1` permite revisar hasta cuatro roles por página con sus permisos base, requisitos, exclusividad y aprobación. Los permisos efectivos pueden variar por canal.
- `/welcome preferences language:es interest:nft profile:collector` guarda preferencias por servidor y muestra una vista previa privada para futuros saludos públicos. Usa `clear:True` para borrarlas. Antes de elegir, se usa el idioma del servidor. Los administradores pueden configurar `/welcome translation` para español o inglés con los marcadores `{mention}`, `{user}`, `{server}`, `{membercount}`, `{profile}` e `{interest}`.

## Compatibilidad

Para mantener el límite de 100 comandos principales, usa `/server_stats info` en lugar de `/serverinfo` y `/security warnings` en lugar de `/warnings`. Los nombres anteriores se conservan como comandos de texto con el prefijo del servidor.
