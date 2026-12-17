# Protección de comunidades

Guardian se carga junto a los demás cogs. Reinicia el bot y sincroniza los comandos slash después de actualizar. Necesita los intents Members y Message Content habilitados en Discord y en el bot.

## Anti-raid

- `/antiraid status`: configuración actual.
- `/antiraid setup threshold:8 window:15 duration:600`: ocho entradas en quince segundos activan diez minutos de protección.
- `/antiraid channel channel:#moderacion`: canal de avisos.
- `/antiraid quarantine role:@Cuarentena`: rol opcional ya configurado por el administrador para restringir acceso.
- `/antiraid enable on:true`: activar; `false` desactiva futuras detecciones.
- `/antiraid lockdown minutes:10`: bloqueo manual.
- `/antiraid unlock`: restaurar ahora.

El bloqueo eleva la verificación y restringe mensajes y creación de hilos en canales de texto existentes, incluyendo roles con permisos explícitos de escritura. Administradores y permisos individuales pueden seguir escribiendo. El bot necesita Manage Server, Manage Roles y acceso a los canales. Los cambios que fallen se indican en la alerta. Los snapshots se guardan antes de modificar permisos y se recuperan después de un reinicio; si Discord falla al restaurar, se reintenta cada minuto. El rol opcional se aplica a los miembros de la oleada y se retira al finalizar. No se expulsa ni banea automáticamente. Desactivar la detección no cancela la recuperación pendiente.

## Scams compartidos

`/report_scam user:@usuario reason:...` crea un reporte pendiente. Solo el dueño del bot lo aprueba. Para publicar y bloquear dominios revisados, usa el prefijo del servidor, por ejemplo:

```
.scamreports approve 42 evil.example otro-dominio.example
```

Aprobar desde los botones publica el reporte sin bloquear automáticamente los enlaces de evidencia. Las capturas o enlaces a Discord pueden ser pruebas legítimas. La lista de dominios bloqueados se comparte por MongoDB y se actualiza cada minuto. También se bloquean subdominios y se revisan ediciones de mensajes. Las aprobaciones pendientes de sincronización se reintentan automáticamente.

- `/scamguard enable on:true`: activar el borrado en este servidor.
- `/scamguard add domain:evil.example`: añadir un dominio (solo dueño del bot).
- `/scamguard remove domain:evil.example`: retirarlo (solo dueño del bot).
- `/scamguard list`: consultar los dominios.

Necesita Manage Messages para borrar mensajes. Las entradas antiguas de tipo usuario ya guardadas se siguen respetando; las aprobaciones nuevas solo añaden los dominios indicados explícitamente.

## Suplantación

- `/impersonation enable on:true`: activar.
- `/impersonation channel channel:#moderacion`: canal privado recomendado para avisos.
- `/impersonation threshold value:0.85`: similitud mínima; un valor menor genera más avisos.

Compara nombres normalizados con los administradores y el dueño del servidor, y avatares personalizados mediante una huella visual. Revisa entradas, cambios de apodo, nombre y avatar. Una coincidencia solo envía un aviso para revisión humana; no aplica sanciones. Puede producir falsos positivos y no garantiza detectar toda suplantación. Suprime avisos repetidos durante cinco minutos. Sin canal configurado usa el canal del sistema.

Toda la configuración requiere Administrator tanto con prefijo como con slash. Los tres módulos vienen activados por defecto; revisa los umbrales y el canal de avisos antes de usar el bot en una comunidad grande.
