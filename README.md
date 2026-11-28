<div align="center">
  <img src="assets/logo.png" alt="logo" width="200" height="auto" />
  <h1>Burdamix</h1>
  <p>Baja tus canciones, álbumes y playlists de Spotify como archivos MP3.</p>
</div>

Spotify no permite descargar su audio, así que el programa **lee la lista en Spotify y busca cada canción en YouTube**,
descarga el audio que mejor coincide (compara la duración, el título y el artista con los de Spotify), lo convierte a MP3
y le pone título, artista, álbum, año y portada. También completa las etiquetas y la portada de canciones que ya tengas.

> Proyecto basado en [couldbejake/spotify2mp3](https://github.com/couldbejake/spotify2mp3). Úsalo solo con música
> que tengas derecho a guardar; bajar audio de YouTube va contra sus términos de servicio.

---

## Cómo conseguirlo (Windows)

La forma más fácil es bajar el programa desde la sección **[Releases](https://github.com/jesusobando32/Burdamix/releases)**:

| Archivo | Para qué |
|---|---|
| `Burdamix-Setup.exe` | **Instalador (recomendado).** Se instala sin pedir permisos de administrador, con acceso directo y desinstalador. Las canciones quedan en `Música\Burdamix`. |
| `Burdamix-portable.zip` | Versión portable: descomprímela y abre `Burdamix.exe`. Las canciones y la configuración quedan en su misma carpeta. |

Por ahora son versiones de prueba (*pre-release*). Windows puede avisar de «editor desconocido» porque el programa no está firmado
(firmarlo cuesta dinero): pulsa **Más información** y luego **Ejecutar de todas formas**.

**Desde el código** (para probar lo último o para desarrollar): instala **Python 3.10 o más nuevo**
(marca «Add python.exe to PATH»), descarga el proyecto, instala las dependencias con
`pip install -r requirements.lock yt-dlp` y abre la ventana con **`abrir_ventana.bat`** (o `python gui_app.py`).
Las canciones quedan en la carpeta `downloads` del proyecto.

## La ventana

Burdamix tiene una ventana con un menú a la izquierda, al estilo de un asistente de IA:

| Menú | Qué hace |
|---|---|
| **Descargar canciones** | Pegas el enlace de una canción, álbum o playlist; ves la lista con portadas, marcas las que quieres y descargas. El progreso y los errores salen en la misma pantalla. |
| **Mis favoritos** | Tus «Me gusta» más recientes (50, 100, 200, 500, todas o el número que escribas). |
| **Completar etiquetas** | Elige canciones que ya tengas (o suéltalas en la ventana) y Burdamix escribe en ellas título, artista, álbum, año, género, número de pista y portada. Ver la sección de abajo. |
| **Tutorial · Iniciar sesión** | Los pasos para conectar el programa con Spotify, con los campos para pegar el Client ID y el Client secret. |
| **Preguntas frecuentes** | Las dudas más comunes. |
| **Configuración** | Carpeta de descargas, **nombre de los archivos**, canciones a la vez, saltar intros, sesión del navegador y actualizar yt-dlp. |

## Buscar una canción escribiendo su nombre

En el cuadro de la pantalla principal puedes escribir, por ejemplo, `badtrip mora` en vez de pegar un enlace. **No necesitas cuenta de Spotify ni ninguna clave.**

1. El programa busca los datos oficiales de la canción (título, artista, álbum, duración, año, pista y portada) en Deezer. Si Deezer no responde, usa iTunes, y como último recurso YouTube Music. Si un servicio te rechaza (por ejemplo Deezer en algunos países o con VPN), no vuelve a preguntarle durante esa sesión.
2. Te enseña hasta 5 resultados con el primero marcado. Si no es el que querías, marca otro.
3. Busca en YouTube y elige el video que más se parezca a la canción oficial: gana el canal del propio artista (o «Artista - Topic»), el que tenga una duración casi igual y que no sea un en vivo, remix, karaoke, 8D, etc.
4. Lo convierte a MP3 y lo etiqueta con los datos oficiales y la portada.

Con YouTube Music no se conocen el año ni el número de pista; con Deezer e iTunes sí.

### Álbumes y artistas

- Si lo que escribes es el nombre de un álbum (`microdosis mora`), arriba aparece una tarjeta **Álbum completo**. Al abrirla ves todas sus pistas, marcadas, y se guardan numeradas y con las mismas etiquetas en `albums\Artista - Álbum`.
- Si escribes solo el nombre de un artista (`mora`), aparece una tarjeta **Artista**: sus 50 canciones más populares (sin marcar) y su **discografía** completa; cada álbum se abre y se descarga con un clic. Los sencillos están en un desplegable.
- **Volver** regresa a la lista anterior. Un álbum nunca se descarga en la carpeta de otra lista.
- No hay un botón para bajar toda la discografía de una vez: es más seguro hacerlo álbum por álbum (YouTube puede bloquear una conexión que pide cientos de canciones seguidas).

## Conectar con Spotify (solo la primera vez)

Solo hace falta para pegar enlaces de Spotify (canciones, álbumes, playlists y favoritos).

Spotify obliga a que cada persona cree su propia “app” gratuita; así el programa puede leer tus playlists.
La primera vez, la ventana abre directamente el **Tutorial · Iniciar sesión**, que te guía con estos pasos y tiene los campos para pegar tus datos:

1. Entra a <https://developer.spotify.com/dashboard> e inicia sesión con tu cuenta de Spotify.
2. **Create app**. Nombre y descripción: lo que quieras.
3. En **Redirect URI** pega exactamente `http://127.0.0.1:5000/callback` (el Tutorial tiene un botón para copiarla) y pulsa **Add**.
4. Marca **Web API**, acepta los términos y pulsa **Save**.
5. Abre tu app > **Settings**. Copia el **Client ID** y el **Client secret** (*View client secret*) y pégalos en el Tutorial.

Tu usuario y contraseña de Spotify **nunca** se piden. El Client ID, el Client secret y tu sesión se guardan en una carpeta privada de tu usuario (`%LOCALAPPDATA%\Burdamix\` en Windows; en la versión portable, la carpeta `datos` junto al programa), **fuera del proyecto**: así no se sincronizan con OneDrive ni viajan dentro de la carpeta si se la pasas a alguien.

Para **tus playlists y tus favoritos** hace falta además iniciar sesión (paso 2 del Tutorial): se abre el navegador para que pulses **Aceptar**. Tienes 3 minutos. Si cambias de app de Spotify, vuelve a pasar por el Tutorial.

## Biblioteca y reproductor

La pestaña **Biblioteca** lista todo lo que hay en tu carpeta de descargas (mp3, flac, m4a, ogg y opus), con buscador y orden por artista, título o recientes. Al pulsar una canción empieza a sonar y la **barra de abajo** la sigue reproduciendo aunque cambies de pestaña.

### Cómo se ordena

La biblioteca tiene cuatro secciones, que son solo formas de mirar los mismos archivos (no se mueve ni se copia nada):

- **Álbumes y Playlists** son una caja de discos: las fundas, con su vinilo, se recorren con la rueda del ratón, las flechas o arrastrando. Salen de las carpetas `albums/` y `playlists/` de tus descargas; la portada de un álbum es la suya, y la de una playlist es un mosaico de sus cuatro primeras canciones. Al pulsar una funda se abre su página.
- **Me gusta:** las canciones a las que les das el corazón (en la lista o en la barra del reproductor) y las que bajaste como «Me gusta» de Spotify (carpeta `liked/`). Si una canción existe como dos archivos (por ejemplo en un álbum y en `liked/`), cuenta como una sola canción: el corazón se ve en las dos y quitarlo lo quita de las dos.
- **Playlists tuyas:** la primera funda de Playlists crea una nueva; en el menú «⋯» de cualquier canción eliges «Añadir a playlist». Se guardan en un archivo aparte (`collections.json`, en la carpeta de datos del programa) y solo apuntan a los archivos: si renombras una canción desde Completar etiquetas, sigue en sus playlists.
- **Canciones:** todos los archivos, con buscador y orden.

**Eliminar una canción:** menú «⋯» de la fila (o clic derecho) → «Eliminar de la biblioteca». Pide confirmación y la manda a la **Papelera de Reciclaje** de Windows, así que se puede recuperar desde allí.

### Reproductor

- **Controles:** reproducir/pausa, anterior/siguiente, barra de progreso con salto exacto, volumen, aleatorio y repetir (nada, toda la cola o una canción).
- **Cola:** se ve y se edita (arrastra para reordenar, quita canciones; en la biblioteca puedes añadir a continuación o al final).
- **Teclado:** espacio (pausa), flechas izquierda y derecha (±5 s), Mayús + flechas (anterior y siguiente), flechas arriba y abajo (volumen), M (silenciar) y las teclas multimedia.
- **Ecualizador de 10 bandas** con presets (Bajos, Agudos, Pop, Rock, Hip-hop y reggaetón, Electrónica, Jazz, Clásica, Acústica, Voz, Volumen bajo) y **Mis ecualizadores**: tres huecos «Personalizado» (hasta ocho si guardas más) a los que puedes cambiar el nombre. Un ecualizador propio recuerda cada ajuste que le haces. Los presets son puntos de partida moderados, no una verdad absoluta: ajústalos a tu oído.
- **Crossfade** de 0 a 12 s, apagado por defecto: mezcla el final de una canción con el principio de la siguiente.
- Al abrir de nuevo, recuerda la última canción, el volumen, la cola y tus ajustes del ecualizador.
- **Letra** (botón de la barra): letra sincronizada de [LRCLIB](https://lrclib.net) con la línea actual resaltada; clic en una línea para saltar ahí. Los colores de la letra siguen el color de la portada. Si una canción tiene varias versiones de la letra, «Otra versión» las alterna; «Ajustar a lo que oigo» corrige el desfase (un clic) y la velocidad (un segundo clic en una línea lejana). Solo se envían artista, título, álbum y duración; se guarda en tu PC y puedes pegar la tuya.
- **Temporizador para dormir** (luna): 15, 30, 45 o 60 minutos, personalizado o al terminar la canción; baja el volumen poco a poco y pausa. No apaga el ordenador.
- **Windows:** el panel de medios y las teclas ⏯ ⏭ ⏮ controlan la música aunque la ventana esté en segundo plano (el nombre «Burdamix» solo se ve bien con la app instalada).
- **Atrás:** `Esc`, `Retroceso`, `Alt+←` o el botón atrás del ratón salen de un álbum o playlist; pulsar «Biblioteca» o la pestaña activa también. `/` busca.

### Estadísticas, playlists inteligentes y compartir

- **Estadísticas** (menú lateral): tiempo, racha, gráfico y lo más escuchado por semana, mes, año o siempre. Una escucha cuenta a los 30 s o la mitad de la canción. Todo queda en tu ordenador (`plays.jsonl`).
- **Playlists inteligentes** (pestaña Playlists): reglas (artista, álbum, «me gusta», duración, cuándo se añadió, escuchas…) que se recalculan solas. Vienen tres hechas: Recién añadidas, Más escuchadas y Olvidadas.
- **Compartir una playlist** («Compartir» en cada álbum o playlist): un **código** de texto para pegar en un chat, una **tarjeta** con QR (guárdala y mándala como archivo: lleva el código dentro) o un `.m3u8` para otros reproductores. Quien lo recibe usa **Importar** en Playlists: ve cuántas canciones tiene y cuáles le faltan. Viajan nombres, no archivos.

## Completar etiquetas y portadas

Sirve para canciones que ya tienes (de Burdamix o de cualquier otro sitio) y que no muestran bien su nombre, artista o portada
en el reproductor. Se usa desde la ventana, en **Completar etiquetas**:

1. **Elige archivos o una carpeta** (o suéltalos sobre la ventana). Formatos: **mp3** (ID3v2.3, el que leen hasta los equipos más viejos), **flac**, **m4a**, **ogg** y **opus**.
2. Pulsa **Buscar etiquetas**. Burdamix averigua qué canción es a partir de sus etiquetas o de su nombre (`Artista - Título.mp3` o `Título - Artista.mp3`: prueba los dos órdenes y se queda con el que mejor coincide). Si el archivo no dice nada, puedes escribir el título y el artista tú.
3. Si hay una **coincidencia clara** (mismo título, mismo artista y duración parecida), queda lista. Si hay dudas, te muestra de **3 a 5 opciones** (título, artista, álbum, año y tipo: álbum de estudio, sencillo, recopilatorio o en vivo) y tú eliges. El álbum de estudio original va primero.
4. **Revisa los cambios** (qué había y qué quedará) y confirma. **Los cambios se escriben en el archivo y no se pueden deshacer**; por eso siempre se muestran antes.
5. Opcional: **renombrar el archivo** con el estilo que elegiste en *Configuración → Nombre de los archivos* (`Artista - Título`, `Título - Artista` o solo `Título`; el artista siempre queda en las etiquetas). La ventana muestra el nombre que tendrá antes de confirmar. Viene **encendido** (se puede apagar con su casilla y se recuerda).

**Con una carpeta entera** (modo por lotes): los archivos que ya tienen título, artista, álbum, año, número de pista y portada se **saltan**. Las coincidencias claras se aplican con **un solo botón** (después de una confirmación) y las dudosas quedan en la lista para que las revises una por una.

**De dónde salen los datos** (todos gratis y sin iniciar sesión):

| Qué | Servicio |
|---|---|
| Canción, álbum, año, número de pista | [MusicBrainz](https://musicbrainz.org). Se respeta su límite de 1 petición por segundo. |
| Portada | Es un paso aparte, después de las etiquetas, y no depende de qué servicio las dio: se busca con el título, el artista y el álbum en este orden (el más probable primero): **Deezer**, **YouTube Music** (su búsqueda pública, sin cuenta; no es una API oficial y puede cambiar), [Cover Art Archive](https://coverartarchive.org) e **iTunes**. Se verifica que la portada sea del álbum correcto, siempre se pide la de mayor resolución, y un servidor que te rechaza (por ejemplo, por una VPN) se deja en pausa 10 minutos. |
| Respaldo si MusicBrainz no la conoce, y género | Deezer e iTunes. |

Si ningún servicio da la portada, la tarjeta de esa canción tiene el botón **Elegir una imagen…** para ponerla tú (JPG, PNG, WEBP o BMP). Si el motivo es un rechazo (el servidor de imágenes de Deezer, por ejemplo, bloquea algunas **VPN** con un error 403), la tarjeta lo dice.

Las portadas se guardan como JPG de **1000 × 1000 píxeles como máximo**, en el formato que todos los reproductores muestran (baseline, color 4:2:0): una portada en otro formato se convierte. Si un archivo está abierto en otro programa (por ejemplo, en el reproductor), Burdamix avisa y no lo toca: las etiquetas se escriben en una copia que reemplaza al original solo cuando está completa.

> **Todavía no incluido:** identificar una canción por su **huella acústica** (AcoustID), para archivos sin ningún dato. Necesitará
> el programa `fpcalc` (Chromaprint) y una clave gratuita de AcoustID; se añadirá con sus instrucciones de instalación.

## Nombre de los archivos

Tres opciones, en **Configuración → Nombre de los archivos** :

| Opción | Ejemplo |
|---|---|
| Artista - Título (por defecto) | `The Weeknd - Blinding Lights.mp3` |
| Título - Artista | `Blinding Lights - The Weeknd.mp3` |
| Solo el título | `Blinding Lights.mp3` |

El artista, el álbum, el año y la portada siempre se escriben dentro de las **etiquetas** del archivo, así que el reproductor muestra lo mismo
con cualquiera de las tres. Con «solo el título», dos canciones que se llamen igual no se pisan: la segunda queda como `Título (2).mp3`.
Cambiar de opción **no vuelve a bajar** lo que ya tienes con los otros dos nombres completos. Un archivo que solo tiene el título no se
toma por otra canción, así que si pasas de «solo el título» a otra opción, esas canciones se volverían a bajar.

## Cosas que conviene saber

- **Solo playlists tuyas.** Spotify ya no deja que ninguna app lea las playlists de otras personas (da error 403).
  Truco: abre la playlist en Spotify, selecciona todo (`Ctrl+A`), *Añadir a playlist* > *Nueva playlist*, y usa el enlace de tu copia.
  Los **álbumes y canciones sueltas** funcionan con cualquier enlace.
- **Calidad.** Es siempre la mejor que ofrece YouTube: unos 130 kbps, que queda como MP3 de 128 kbps. Pedir 320 no mejora nada, porque YouTube no tiene más.
- **Velocidad.** Medido con un álbum de 14 canciones: 2 a la vez = 70 s, 4 = 41 s, 8 = 32 s. Por eso el valor por defecto es 5 (se cambia en Configuración): subir más rinde poco y aumenta el riesgo de que YouTube te limite.
- **Dónde quedan las canciones.** Instalado: `Música\Burdamix`. Portable: junto al programa. Desde el código: `downloads` del proyecto. En todos los casos puedes cambiarlo en **Configuración**, y dentro hay una carpeta por álbum o playlist.
- **Cancelar.** El botón **Cancelar** de la ventana deja terminar las canciones que ya empezaron y conserva todo lo descargado.
- **Se puede cortar y reanudar.** Si una canción ya está en la carpeta, se salta. Pega otra vez el mismo enlace y sigue donde quedó.
- **«Me gusta» con muchas canciones.** En **Mis favoritos** eliges cuántas de las más recientes ver (50, 100, 200, 500, todas o un número). Pide a Spotify solo esas.
- **Videos para mayores de edad.** Si la única versión de una canción está marcada para mayores de edad, YouTube exige iniciar sesión. En **Configuración → Usar mi sesión de YouTube** eliges el navegador donde ya la tienes abierta (Firefox es el que mejor funciona; si usas Chrome o Edge, ciérralo antes). Solo se lee ese navegador y solo si lo eliges.
- **Canciones saltadas.** Al final, la ventana lista cuáles no se pudieron bajar, por qué, y qué hacer. Archivos locales y podcasts de una playlist se ignoran.
- **Intros e interludios** (pistas muy cortas) se saltan por defecto; se puede apagar en Configuración.

## Problemas frecuentes

| Síntoma | Qué hacer |
|---|---|
| «Spotify no aceptó esos datos» | Copia de nuevo el Client ID y el Client secret, completos y sin espacios. |
| «El puerto 5000 está ocupado» | Cierra el programa que lo usa y reintenta el inicio de sesión. |
| Muchas canciones saltadas con «No encontré una versión con la misma duración» | Normal en temas muy nuevos o raros: el programa prefiere saltar antes que bajar una versión equivocada. |
| Dejó de funcionar de golpe | YouTube cambia seguido. En **Configuración → Buscar actualización** se baja la versión nueva de `yt-dlp` (hace falta internet); después cierra y abre el programa. |
| «YouTube pidió comprobar que no eres un robot» | Pasa a veces con un video concreto: el programa prueba solo otra versión de la canción y reintenta al final. Si siguen saltadas, espera unos minutos y pega **el mismo enlace**: solo baja las que faltan. Una VPN o una red compartida lo provoca más. |
| «YouTube te está bloqueando» | Tras 5 canciones seguidas rechazadas, el programa se detiene para no empeorarlo. Espera un rato (a veces una hora) o cambia de red y pega el mismo enlace. |
| La portada está en el archivo pero el reproductor de Windows no la muestra | Algunos reproductores guardan en memoria lo que sabían del archivo y no lo actualizan. Quita la carpeta de la biblioteca del reproductor y vuelve a agregarla (VLC y el Explorador sí la muestran). |
| Una portada no se pudo bajar («negó el acceso (403)») | Algunos servidores bloquean las VPN. Prueba sin ella, o usa el botón **Elegir una imagen…** de la tarjeta. |

## Versión de consola (sin mantenimiento)

Burdamix empezó como un programa de texto. **Ya no se actualiza**: todo lo nuevo (la ventana, **Completar etiquetas**, el buscador de portadas,
el instalador, el nombre de los archivos y las mejoras de errores y portadas) existe **solo en la ventana**. La consola sigue incluida en el
proyecto y funciona, pero sin mantenimiento. La última versión de consola está guardada con la etiqueta
[`consola-final`](https://github.com/jesusobando32/Burdamix/tree/consola-final).

### Inicio rápido

1. Instala **Python 3.10 o más nuevo** desde <https://www.python.org/downloads/>.
   Durante la instalación **marca la casilla “Add python.exe to PATH”**.
2. Descarga este proyecto (botón verde *Code* > *Download ZIP*) y descomprímelo.
3. Haz **doble clic en `iniciar.bat`**.
   La primera vez instala todo lo necesario (unos 2 minutos). Después abre el programa guiado.
4. Sigue las instrucciones de la pantalla. La primera vez te explica, paso a paso, cómo conectarlo con Spotify (ver «Conectar con Spotify», arriba).

Los MP3 quedan en la carpeta **`downloads/`**.

En Mac o Linux:

```bash
pip install -r requirements.txt
python spotify2mp3.py
```

### Cómo se usa

**Modo guiado** (lo más fácil): abre `iniciar.bat` (o `python spotify2mp3.py`), pega el enlace y elige la calidad.

Para tus canciones con **“Me gusta”**, en vez de un enlace escribe:

| Escribes | Qué pasa |
|---|---|
| `like it` | Te muestra tus **últimas 200** (las más recientes primero) |
| `like it 50` | Te muestra las **últimas 50** (o el número que pongas) |
| `like it all` | Te muestra **todas** |

Primero ves la lista (con la fecha en que guardaste cada una y cuántas ya tienes) y el programa pregunta **“¿Quieres descargarlas? (yes/no)”**. Con `yes` baja exactamente esas; con `no` no hace nada.

Para sacar el enlace: clic derecho en la canción, playlist o álbum > *Compartir* > *Copiar enlace*.
En el móvil: tres puntos > *Compartir* > *Copiar enlace*. Los enlaces cortos `spotify.link` no funcionan; ábrelos en el navegador y copia el enlace largo.

**Línea de comandos:**

```bash
python spotify2mp3.py -s "https://open.spotify.com/track/..."        # una canción
python spotify2mp3.py -a "https://open.spotify.com/album/..."        # un álbum
python spotify2mp3.py -p "https://open.spotify.com/playlist/..."     # una playlist TUYA
python spotify2mp3.py -l                                              # tus canciones con “Me gusta”
python spotify2mp3.py -l --last 50 --dry-run                         # ver tus 50 más recientes, sin descargar
python spotify2mp3.py -l --last 50                                   # bajar solo esas 50
```

| Opción | Para qué |
|---|---|
| `-q high` | `low` (≤50 kbps), `medium` (≤80 kbps), `high` o un número en kbps. **`high` = la mejor calidad que ofrece YouTube** (unos 130 kbps, que queda como MP3 de 128 kbps); es el valor por defecto. Pedir más, por ejemplo `320`, no mejora nada: YouTube no tiene más, así que se usa lo máximo disponible. |
| `--workers 5` | Canciones que se bajan a la vez (1–8). Por defecto 5. |
| `--max-length 30` | Descarta videos más largos que esto (minutos). |
| `--min-views N` | Descarta videos con menos reproducciones (apagado por defecto). |
| `--keep-interludes` | Descarga también los interludios (por defecto se saltan). |
| `--naming` | Cómo se llaman los archivos: `artist-title` (por defecto, `Artista - Título.mp3`), `title-artist` o `title` (solo el título). El artista siempre queda dentro de las etiquetas. |
| `--last 50` | Con `-l`: solo tus **50 canciones más recientes** de “Me gusta” (Spotify las ordena de la más nueva a la más vieja). Si tienes miles, no hace falta bajarlas todas. |
| `--ask` | Muestra la lista primero y pregunta **yes/no** antes de descargar (es lo que hace `like it` en el modo guiado). |
| `--dry-run` | Solo **muestra la lista** (con la fecha en que la guardaste y cuántas ya tienes) y no descarga nada. Sirve para ver cuántas detecta antes de bajar. |
| `--short-max 50` | Se salta cualquier tema de esta duración o menos, se llame como se llame (segundos). |
| `--interlude-max 70` | Se salta un tema llamado *interlude*, *interludio*, *skit* o *prelude* si dura esto o menos. |
| `--intro-outro-max 95` | Se salta un tema llamado *intro* u *outro* si dura esto o menos; si dura más, es una canción y se baja. |
| `--cookies-from-browser firefox` | Para videos con restricción de edad (ver abajo). |
| `--setup` | Repetir la conexión con Spotify (también cierra la sesión anterior). |
| `--no-update` | No buscar una versión nueva de yt-dlp. |


## Para desarrolladores

```bash
pip install -r requirements.lock yt-dlp pytest mutagen
python -m pytest tests
```

**Ventana.** `gui_app.py` abre la ventana (PyWebView); `gui/backend.py` es lo que la página puede pedirle al programa y `gui/web/` es la página (HTML, CSS y JavaScript sin librerías externas; abierta en un navegador con `?demo` usa datos de mentira para ajustar el diseño). Los trabajos largos corren en hilos y la página pregunta por novedades.

**Etiquetas y portadas.** `autotag.py` coordina la búsqueda y el ranking; `covers.py` busca la portada como un paso aparte; `tagwriter.py` lee y escribe etiquetas con `mutagen`; cada servicio está en `apis/` (`musicbrainz.py`, `deezer.py`, `itunes.py`, `ytmusic.py`) con un cliente HTTP común (`apis/metadata_http.py`) que limita las peticiones y envía el User-Agent. Las pruebas están en `tests/test_autotag.py` y no usan internet.

**Versiones fijas.** `requirements.lock` tiene las versiones exactas (con hashes) con las que se probó todo, y es lo que instalan el compilado y `iniciar.bat`.
`yt-dlp` queda fuera a propósito: se actualiza solo. Para subir versiones, edita `requirements.in` y regenera:

```bash
pip install pip-tools
pip-compile --generate-hashes --allow-unsafe --strip-extras -o requirements.lock requirements.in
```

**Compilar.** `build_exe.bat` crea el programa con PyInstaller y el zip portable en `build_out\`; `build_installer.bat` crea el instalador (hace falta Inno Setup 6).

### Mejoras de Ingeniería y Escalabilidad (Rama `movil` / `feat/burdamix-engineering-optimization`)

- **Índice SQLite + FTS5 (`library_index.py`) y listas virtualizadas (`gui/web/virtual.js`)**: la biblioteca y la cola paginan y virtualizan el DOM para manejar **10.000 – 25.000 canciones** con arranque en frío inferior a medio segundo y búsqueda FTS5 en milisegundos.
- **Gestor de descargas y Centro de Diagnóstico (`download_manager.py`, `download_errors.py`, `download_diagnostics.py`)**: cola persistente en SQLite, clasificación de errores y panel de diagnóstico/reparación local en *Ajustes*.
- **Papelera propia de 30 días y lotes de etiquetas (`gui/tags_jobs.py`)**: restauración/vaciado desde la interfaz con purga automática de >30 días, y etiquetado masivo con pausa/reanudación y bloqueo por archivo.
- **Dependencias actualizadas**: eliminado `moviepy` (FFmpeg se invoca directamente) e incorporado `yt-dlp-ejs>=0.3.0` para resolución moderna de `yt-dlp`.
- **Informe técnico completo y benchmarks**: ver [`docs/engineering/qa-optimization/FINAL_REPORT.md`](docs/engineering/qa-optimization/FINAL_REPORT.md).
