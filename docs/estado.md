# Estado del proyecto

## Qué quiere el usuario

- Un agente que juegue por él al Texas Hold'em en la app que usa con sus amigos, en el ordenador «sí o sí».
  No sabe cómo se llama la app. No quiere una página para jugar con sus amigos.
- **Solo recomendaciones** (30-12: pidió quitar el modo automático; está quitado del todo). Él juega en una
  pantalla y en la otra ve qué haría Farol y si lo que ha hecho estaba bien. Quiere aprender mientras juega.
- Una página nuestra con el análisis en directo y un botón **«Ya estoy sentado»**.
- **Nuevo: una barra para elegir su manera de jugar.** De serie, «Estándar», que tiene que ser la perfecta.
  Según cómo se sienta ese día, más riesgo o más seguridad, y las opciones extra que convengan.
- Extra: juegos contra la máquina para cuando se aburra.
- Leer todos los libros e investigaciones legales que se pueda para mejorar el cerebro.
- Está fuera de casa. Al volver mandará 2 o 3 capturas de la app (su turno con los botones, y con cartas en
  el centro). No hace falta esperarlas.

## Prueba visual en Windows: incidencias comunicadas por el usuario (30-12-2026)

En la primera prueba con la aplicación privada de escritorio, el usuario comunica:
- La lectura visual falla algunas veces.
- El análisis tarda demasiado.
- La recomendación puede aparecer después de que el usuario ya haya pulsado una acción.
- No está claro que las regiones y la lectura estén calibradas para esa mesa.

Inspección inicial del código:
- `pilot.py`: exige dos lecturas consecutivas con la misma clave antes de aceptar el turno; `MIN_CONFIDENCE = 0.8`; `PATIENCE = 2.0` s; `THINK = 2.0` s. El consejo final solo se publica al completar la simulación o alcanzar el límite.
- `TableReader`: cuando no dispone de un perfil completo de la mesa, busca las cartas por toda la imagen seleccionada mediante una pirámide de escalas y vuelve a interpretar cada imagen que cambia.
- `Profile.from_view()` existe, pero aún hay que verificar que la interfaz de la versión actual realmente cree y guarde un perfil útil en `%APPDATA%\\Farol\\mesa.json`; `learned` depende de que haya botones guardados en ese perfil.
- El valor de confianza mostrado es una puntuación interna; todavía no está calibrado como probabilidad real de acierto para la aplicación privada.
- Las pruebas visuales disponibles usan mesas sintéticas. Falta validarlas con capturas reales de la app privada.

Siguiente trabajo:
1. Obtener capturas de prueba de la app privada: turno del héroe con botones, turno de rivales, flop/turn/river y cambios de apuesta; usar fichas ficticias o tapar nombres si hace falta.
2. Verificar y completar el flujo de calibración/perfil para cartas, bote, stacks, apuestas, asientos y botones.
3. Medir por separado tiempo de captura, OCR, detección de cartas, reconstrucción de acciones y simulación.
4. Reducir el coste de lectura repetida aprovechando regiones conocidas/perfil y evitando reprocesar elementos estables.
5. Mostrar explícitamente estados provisionales y no presentar una recomendación como final hasta que la lectura y la situación estén validadas.
6. Repetir pruebas en Windows con distintas resoluciones y escalas. No reducir umbrales de confianza ni tiempos de análisis sin comparar antes la precisión.

## Hecho

- Motor completo, plan entrenado (150 vueltas) e instalado. 35 + 13 pruebas pasan.
- Fuerza medida a 100 ciegas: plan solo +80 ± 8 bb/100; Farol completo contra una mesa de aficionados
  simulados +281 ± 43 bb/100 en 12.000 manos. Son bots nuestros, no personas.
- Operación `think` del motor: con `more` suma simulaciones a la misma situación; también analiza cuando no
  es el turno del héroe.
- Piloto: simula sin parar y manda `analysis` y `busy` a la página, también entre turnos.
- Página rehecha en cuatro secciones: `#directo`, `#jugar` (mesa libre, duelo, torneo), `#mano`, `#marcador`.
- Redes que leen cartas entrenadas, calibradas y exportadas (`cartas.onnx`, `cartas_buscar.onnx`).

## A medias o sin comprobar

- **La página nueva no se ha abierto todavía en el navegador**: puede tener fallos. Archivos cambiados:
  `analysis.js`, `live.js`, `practice.js`, `advisor.js`, `mode.js`, `app.js`, `index.html`, `farol.css`.
- `test_pilot.py::test_plays_hands_by_itself` falla en los dos casos por una mano sin contar: en las dos
  vueltas finales el piloto ya juega la mano siguiente. Parece cosa de la prueba; hay que confirmarlo.
- La visión la escribió un ayudante que se cortó. Falta leerla con calma, pasar `test_vision_*.py` con los
  modelos nuevos, medir en mesas reales y ajustar `MIN_CONFIDENCE` en `pilot.py`.
- `follower.acted` cambia la mano que ya se ha mandado a la página: conviene enviar una copia.
- `__main__.py` abre `#piloto`; ahora la sección es `#directo`.
- No se ha probado en el Windows real del usuario ni con la aplicación privada de su amigo. La rama ya incluye `.github/workflows/windows.yml`, que hace una comprobación automatizada en Windows, pero eso no sustituye la prueba con su mesa real.

## Decisión sobre la parte en directo



Objetivo: probar Farol con esa aplicación privada. La vía preferida sigue siendo la conexión explícita
`POST /api/mesa` (`docs/conexion.md`). Si el amigo no puede integrar el envío, se evaluará el lector visual
local ya existente (`screen.py` + `vision/table.py`) sobre capturas de esa aplicación. No automatizar clics
ni jugar por el usuario: Farol solo recomienda. Mantener el aviso visible para todos (`help_shown: true`) y
enviar únicamente las cartas del héroe. Antes de ajustar la detección, pedir capturas de la aplicación real
(su turno, apuestas y cartas comunitarias) y validarlas. No extrapolar esta configuración a otras salas o
aplicaciones de póker.

Hechos de POKER 2: 1 (todo dentro), 2 (página en el navegador) y 3 (barra de manera de jugar; altibajos por
mano: 25,7 muy seguro, 28,4 seguro, 29,0 estándar, 29,2 atrevido, 31,7 muy atrevido).

## Pendiente, en orden

### POKER 2

1. **El todo dentro está mal valorado (grave en automático).** Si la app solo ofrece subida mínima y todo
   dentro, con 100 ciegas Farol va con todo con AQ o TT y cree ganar +22 a +26 bb. Se reproduce con
   `think(hand, raises=[40, 2000])`. Con tamaños libres no pasa. Causa probable: `ctx::options` no ofrece
   ese todo dentro al entrenar (más de 28 ciegas al abrir, 45 ante subida), así que en `model::respond` los
   rivales contestan como a una subida normal y pagan de más. Arreglo: ante apuestas mucho mayores que las
   entrenadas, que paguen según el precio y su mano (orientativo: 5 % de las manos con 100 ciegas, 15-20 %
   con 20, 30-35 % con 10, algo más los aficionados), o entrenar esas situaciones. Mirar también las
   apuestas enormes después del flop. Añadir pruebas.
2. **Página en el navegador**: abrir las cuatro secciones a 360, 820 y 1280 px, y corregir.
3. **Barra «Mi manera de jugar»**, visible en directo, en jugar y a mano, y cambiable a media mano:
   - Riesgo en cinco posiciones: muy seguro, seguro, **estándar**, atrevido, muy atrevido. En el motor,
     valor = ganancia media − a · varianza / 2, con a = 0 en estándar; hay que guardar la suma de cuadrados
     de cada opción en `Tally`. Con un tope a lo que puede costar frente a la mejor jugada, para que
     «atrevido» no sea «tonto».
   - Ajustes finos: faroles (menos, los justos, más), manos que juega (pocas, las justas, muchas) y cómo son
     sus amigos (normales, lo pagan todo, serios, locos), que cambia el perfil inicial de los rivales.
   - Enseñar siempre lo estándar al lado y cuánto se renuncia: «Tranquilo: cedes 0,3 ciegas de media».
   - En estándar el resultado debe ser idéntico al actual. Medir cada posición: ganancia y altibajos.
4. **`farol/windows.py`**: lista de ventanas (Windows con ctypes, macOS con Quartz, Linux con python-xlib).
   Fuentes `auto` y `ventana` en `service.py`, que hoy solo admite `pantalla` y `android` aunque la página ya
   ofrece las cuatro. En `auto`, probar el lector en cada ventana y quedarse con la que tenga mesa; si no
   aparece en 6 segundos, mandar `windows` en el estado del piloto para que elija el usuario. No clicar si
   otra ventana tapa el punto.

### POKER 3

**Mesa privada propia: no quiere crear otra**, porque juega en la aplicación de escritorio que hizo su amigo.
Sí quiere probar una lectura visual local de esa aplicación privada si el amigo no puede integrar el envío.
Todos los participantes conocen y aceptan el uso de Farol. Sigue en pie la decisión de probar primero la
conexión documentada y, como alternativa, la visión local restringida a esa aplicación.

**Hecho: conexión con la página del amigo** (`link.py`, `POST /api/mesa`, instrucciones en `docs/conexion.md`). La
página manda la mano; exige `help_shown: true` (todos ven que juega con ayuda) y rechaza cartas ajenas. La sección
«En directo» aconseja y comenta la última jugada. Probado con `herramientas/pagina_amigo.py`, no con la página
real. Falta que el amigo la conecte y **el paso 6, para que el usuario pueda abrir el programa en su ordenador**.

5. Juegos contra la máquina: jugar entero un duelo y un torneo en el navegador; marcador con los resultados
   (`practice.finished` ya llega a `scores.js` como `games`, pero aún no se enseña).
6. Entrega: `README.md` y `INICIAR.bat` ya existen, y `.github/workflows/windows.yml` comprueba el arranque
   y las pruebas en un runner de Windows. Falta verificar la instalación en el Windows real del usuario,
   comprobar un ZIP completo de entrega y decidir si hacen falta lanzadores y pruebas para macOS. La rama
   `main` está vacía: el trabajo actual está en `claude/amazing-edison-xtceeu`.

### POKER 4

7. Partida completa en PokerTH (`agente/entrenamiento/pokerth.sh`).
8. Lecturas: aplicar lo aprendido al motor y resumirlo en `docs/lecturas.md`, citando fuentes.
9. Medir la fuerza (seis jugadores, mano a mano, pilas cortas y largas) y revisión final de código y seguridad.
