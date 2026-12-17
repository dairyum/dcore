# DCORE Live en Windows

Abre una consola para el bot y otra para el dashboard en la carpeta del proyecto. Cada servicio se actualiza de forma independiente. Usa **Ctrl+C** en la consola del servicio que quieras apagar. Si usabas el arranque conjunto anterior, ciérralo una vez antes de abrir las dos consolas.

| Inicio | Servicios supervisados |
| --- | --- |
| `python app.py` o doble clic en DCORE Live.cmd | Solo Discord |
| `python dashboard/app.py` o doble clic en Dashboard Live.cmd | Solo el dashboard |
| `python start_all.py` | Discord, dashboard y Telegram si tiene token |
| `python start_all.py discord` | Solo Discord |
| `python tg.py` | Solo Telegram |
| `python start_all.py --build` | Una compilación local de la web, sin arrancar servicios |

El dashboard conserva su puerto 5001. Puedes abrirlo en [localhost](http://127.0.0.1:5001/). El lanzador usa el mismo Python con el que lo inicias, las dependencias de requirements.txt y el Vite instalado en dashboard/node_modules. Cuando agregues dependencias, instálalas en ese entorno antes de guardar el código que las necesita.

## Base de datos compartida

Ambos procesos leen `MONGO_URI` y `MONGO_DB` del mismo archivo `.env` en la raíz del proyecto. Cada uno abre su propia conexión. Si falta `MONGO_DB`, usan `tempest`. Las variables definidas en la consola tienen prioridad, por lo que deben coincidir en ambas consolas.

## Al guardar

- El supervisor agrupa cambios durante dos segundos. Vigila los comandos, módulos, imágenes, fuentes, configuración, backend, archivos de React y recursos públicos. Ignora el propio resultado de la compilación, los registros y los datos generados por el bot.
- Antes de sustituir un proceso verifica la sintaxis del Python modificado y la configuración principal de Discord. Si la comprobación falla, corrige el archivo y guarda de nuevo. La validación de sintaxis no detecta fallos de ejecución ni dependencias faltantes.
- Los procesos Python se cierran antes de iniciar sus reemplazos. La reconexión puede interrumpir interacciones en curso. El cierre tiene hasta 40 segundos de margen. Si un proceso termina inesperadamente, los reintentos comienzan a los tres segundos y aumentan hasta un minuto.
- Vite compila aparte. Si falla la compilación, conserva la web anterior y vuelve a intentarlo al guardar. La nueva página de entrada se instala después de los recursos. Las pestañas abiertas desde una compilación Live revisan la versión cada 20 segundos mientras están visibles. En pantallas sensibles o después de editar un campo, usa **Update available · Reload** una vez que hayas guardado tu trabajo.
- Si modificas el propio supervisor start_all.py, vuelve a abrir el lanzador para usar la nueva versión.

Todo funciona mientras el PC y la consola estén activos. El lanzador no se instala como servicio de Windows ni publica cambios en un servidor externo.
