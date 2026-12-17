# Pruebas de DCORE antes de publicar

Ejecuta el siguiente comando desde la raíz del proyecto con el entorno de Python 3.11 del bot.

```console
python -m unittest discover -s tests -p test_release_flows.py -v
```

La prueba usa Discord, MongoDB y Alcor simulados. Basta el entorno local de
Python para comprobar los tres flujos.

- Dos confirmaciones para una misma publicación NFT. Se verifica un solo cargo,
  un solo abono, un cambio de dueño y un movimiento en el historial.
- Sorteo abierto al reiniciar. Se conservan las entradas y los botones del
  mensaje siguen funcionando. Al cerrar, los premios se pagan una vez.
- Alcor devuelve un error HTTP durante la revisión. El rol se conserva y el
  intento se registra. La revisión siguiente vuelve a evaluar el rol.

En GitHub, **DCORE release validation** ejecuta el mismo comando al abrir o
actualizar un pull request. También se puede iniciar manualmente desde
**Actions** antes de publicar.
