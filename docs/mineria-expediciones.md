# Expediciones de minería de DCORE

## Guía de juego

| Comando | Uso |
| --- | --- |
| /mine | Cada bloque conserva el pago ordinario y la posibilidad anterior de suerte ×3. También puede generar un crítico y un hallazgo independientes. |
| /minedash | Abre **Station & prestige** para escoger una estación, gastar créditos y confirmar el prestigio. **Workshop** muestra el hardware y la decoración clásica. |
| /mine_upgrades | Compara una jornada continua en el mismo servidor con cada mejora. Se usa el rango del servidor si hay un token fijo. Con tokens aleatorios se muestran unidades de recompensa base. |
| /mine_stats | Pulsa 7, 15 o 30 días para ver bloques por día y totales por moneda. Cada punto indica un día sin registros. |
| /mine_streak | Consulta los escudos disponibles. Si faltas un único día UTC, al volver se consume un escudo y avanza la racha sin acreditar el día omitido. |
| /mine_compare @usuario | Compara componentes y producción estimada. La recomendación prioriza la mejora relativa de producción por NOVO y después la experiencia. |
| /mine_leaderboard | Cambia entre semana desde el lunes, mes, temporada trimestral y clasificación histórica. Se muestran hasta 200 mineros por período. |
| /mine_boost | Sin argumentos muestra la meta gratuita del servidor. Con 1 a 24 horas solicita confirmación para comprar o extender el multiplicador personal de tokens. |

## Reglas iniciales

- El 8 % de los bloques opta a 5 créditos de taller. El límite global es de 500 créditos al día UTC. Cuando se agota, la minería normal continúa. Los créditos son internos, sin opción de transferencia ni retiro.
- Cada bloque puede aportar cuarzo (16 %), bobina (10 %), cofre (4 %) o insignia fósil (2 %). El resto no tiene hallazgo. Reúne los cuatro para obtener el título Master collector.
- Un cofre o cada séptimo día de racha da un escudo si hay espacio. Caben tres. También puedes canjear 5 créditos por uno.
- Geode y el taller clásico están disponibles de inicio. Frostline cuesta 10 créditos una sola vez. Las estaciones son escenas completas con máquinas, luz y accesorios propios. En Workshop se mantienen los objetos equipables independientes.
- La expedición cambia de rango cada diez bloques. Con 50 puedes confirmar un nuevo prestigio, desbloquear Aurum y reiniciar el contador de expedición a cero. Se conservan las mejoras pagadas y los registros históricos. Los bloques adicionales al umbral no se trasladan al ciclo siguiente.
- Desde el bloque 25 del servidor, incluido ese bloque, todos reciben un 25 % adicional de XP de minería hasta las 00:00 UTC. Los mensajes privados no cuentan para la meta.
- Las estimaciones no incluyen potenciadores temporales, rachas ni cargas de overclock. El resultado real varía con la suerte, el nivel de la red y la liquidez.

## Operación local

La liquidación de /mine requiere transacciones de MongoDB (conjunto de réplicas o clúster compatible). Se registra el identificador de cada solicitud en mine_claims y se programa su eliminación después de siete días. El saldo, la XP, el equipo de expedición, la meta, el presupuesto crítico, el tiempo de espera y los contadores diarios se confirman en una transacción. Ante errores de confirmación revisa la cartera y el historial antes de repetir.

El historial por fecha de mine_daily y la progresión de expedición comienzan con los nuevos bloques. No se generan series retrospectivas a partir de totales históricos. Los límites y las probabilidades están en tools/mine_expedition.py y cogs/mine.py. Las tres ilustraciones se guardan en assets/mine-stations.

Para ejecutar las pruebas de minería con dobles locales usa `python -B -m unittest discover -s tests -p "test_mine*.py"`.
