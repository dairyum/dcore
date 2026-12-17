# DCORE · Acceso y retiros WAX

## Permisos

Los procesos leen la configuración del proyecto al arrancar. Los ID se separan con comas. Para retirar acceso al panel hay que retirar el ID de todas las variables que lo concedan y volver a cargar los procesos.

| Variable | Alcance |
| --- | --- |
| ADMIN_ID | Administradores del panel y de los comandos con control compartido. El primer ID es el administrador principal para las funciones individuales. |
| DASHBOARD_ADMIN_ID | Acceso adicional al panel. No concede permisos en comandos de Discord. |
| AUTHORIZED_WITHDRAWAL_ID | Cuenta individual autorizada en el comando de retiro de la tesorería. Sin valor, la función queda deshabilitada. |
| COOLDOWN_EXEMPT_USER_IDS | Exenciones de espera. Si falta, se usa el primer ADMIN_ID. La exención no autoriza aportes de NFT en Academia. |

## Acceso a servidores

En Admin → Server access se pueden editar ambas listas y descartar el borrador. Los cambios se guardan juntos. Si otra pestaña ya guardó una revisión, el panel avisa antes de sobrescribirla. Recargar descarta las ediciones locales tras confirmación.

La API devuelve identificadores como texto y exige la revisión vigente al escribir. Se conservan las últimas 100 modificaciones con autor, hora y campos en bot_config. Los ID que ya se hubieran redondeado antes de esta versión deben contrastarse con los originales de Discord.

El bot vuelve a leer las reglas al entrar en un servidor y actualiza su copia cada 15 segundos. Guardar una lista no expulsa al bot de servidores existentes. La comprobación de salida se ejecuta al entrar y en el evento de conexión de Discord.

## Retiros WAX

Los retiros nuevos usan transacciones de MongoDB como los intercambios. Si el servidor no permite transacciones, la reserva no se completa y el bot no transmite el retiro. El registro wax_withdrawals utiliza el identificador de la transacción como clave y enlaza el recibo mediante reference. No almacena la clave privada ni la transacción firmada.

| Estado del registro | Interpretación |
| --- | --- |
| reserved | El saldo está retenido. Si pasan dos minutos sin que se inicie el envío, el proceso de recuperación puede devolverlo una sola vez. |
| pending | El envío pudo iniciarse. El bot busca confirmación en el historial sin volver a transmitir ni reembolsar. |
| submitted | El proveedor indicó ejecución para el ID esperado o el historial confirmó la transferencia irreversible. |
| refunded | El bot devolvió una reserva que no llegó a la fase de envío. |

El proceso revisa hasta diez registros vencidos por ciclo de un minuto. Tras 15 minutos sin confirmación, el recibo pasa a revisión y se sigue consultando cada hora. Un error del proveedor o un resultado vacío no bastan para liberar el saldo. Si el resultado continúa siendo incierto, soporte debe revisar el recibo y la transferencia antes de cualquier ajuste. Las operaciones anteriores sin registro no se reconstruyen automáticamente.

## Validación local

- `python -B -m unittest discover -s tests -p test_operational_safety.py` prueba permisos, listas, reservas y recuperación con dobles locales.
- `node --test tests/live_update.test.mjs` comprueba la actualización de la web.
- En PowerShell, establece `$env:DCORE_BROWSER='chrome'` y ejecuta `node tests/guild_rules_preview.mjs` para probar la vista administrativa con solicitudes interceptadas.
- `python -B start_all.py --build` actualiza dashboard/dist sin iniciar el bot ni el servidor.
