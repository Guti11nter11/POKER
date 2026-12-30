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

## Revisión de velocidad y claridad de la conexión (30-12-2026)

El usuario comunicó una medición propia en una partida simulada de 17 turnos: primer consejo en torno a 0,03 s y el más lento en torno a 0,14 s; en 15 turnos la primera decisión coincidió con la final y en 2 cambió al afinarse. Son cifras comunicadas por el usuario para una simulación; no son todavía una medición independiente en la aplicación privada real.

Inspección y cambios en la rama `farol/mejoras-rapidez-interfaz`:
- La conexión estructurada (`POST /api/mesa`) evita captura, OCR y detección de cartas. Debe ser la vía preferida si la aplicación amiga puede enviar el estado de la mano.
- `Link` y `Pilot` comparten el mismo `Brain`, cuyas llamadas se serializan con un `Lock`. La conexión utilizaba tandas de hasta 120 ms (constante compartida `SLICE`). Se ha separado `LINK_SLICE = 0.025` para que la conexión ceda el motor con más frecuencia al recibir nuevos estados. No es un límite duro de latencia: cada llamada individual al motor sigue siendo no interrumpible.
- El consejo se muestra desde la primera tanda como estimación provisional. La interfaz distingue entre «afinando», «recomendación estable» y «mejor estimación con incertidumbre». No se debe presentar el límite de tiempo como certeza.
- La voz solo anuncia una recomendación cuando el motor indica `settled`.
- La tabla de opciones marca explícitamente la fila «Recomendada».
- No se han reducido las simulaciones por tanda, los umbrales de confianza visual ni se ha cambiado la estrategia del motor.

Validación pendiente:
1. Ejecutar y completar GitHub Actions en Windows con la última revisión de esta rama. Una primera ejecución detectó una prueba visual dependiente de la velocidad del runner; se ha cambiado a esperar de forma acotada las actualizaciones. Otra ejecución detectó una carrera durante la limpieza de procesos, ahora tratada como limpieza no fatal.
2. Probar con la aplicación privada real y participantes informados: medir desde cada cambio de estado hasta la primera estimación y hasta `settled`; registrar mediana, percentil 95 y casos en los que cambia la acción.
3. Confirmar que el programador de la página envía la mano completa y en orden, espera cada envío, solo incluye las cartas del héroe y mantiene visible el aviso a todos.
4. Si el primer consejo provisional cambia con frecuencia, revisar el tamaño inicial de muestra y la estabilidad estadística; no ocultar la incertidumbre para aparentar rapidez.
5. Revisar la interfaz en monitor normal y ventana flotante: acción grande, estado de estabilidad, razones y comparativa de EV legibles sin tapar la mesa.

## Auditoría y corrección del modo visual (30-12-2026)

Revisión del código de la rama `farol/mejoras-rapidez-interfaz` y correcciones aplicadas en `farol/visual-provisional`:

- **Recomendación provisional oculta:** el piloto visual publica la primera acción con `phase="pensando"`, pero la interfaz principal y la ventana flotante solo mostraban `phase="consejo"`. Se han cambiado ambas para mostrar la acción durante el afinado, marcada como provisional. La voz sigue reservada para una recomendación estable.
- **Ritmo del lector visual:** `pilot.py` usa tandas de 1.000 simulaciones acumulables y un tramo cooperativo de 25 ms antes de volver a capturar la mesa. La primera estimación llega con menos muestras y se marca provisional; las siguientes continúan el mismo `Tally`. No es un plazo duro: una llamada individual a WebAssembly no se puede interrumpir. El criterio de estabilidad y el límite de pensamiento se mantienen.
- **La seguridad no se ha rebajado:** se conservan las dos lecturas iguales, la confianza mínima 0,8, la paciencia de hasta 2 s ante lecturas dudosas y la distinción provisional/estable.
- Se ha ampliado `test_shows_the_simulations_as_they_come` para comprobar que las tandas provisionales contienen una acción disponible y que la primera tanda respeta el nuevo tamaño.
- En el commit `c020f89`, la CI de Rust ejecutó correctamente 56 pruebas del motor (36 unitarias y 20 de API), incluidas pruebas de all-in grande y apuestas enormes tras el flop. Esa prueba es de Ubuntu y no valida la captura visual ni el rendimiento en el Windows del usuario.
- **CI de Windows aprobada** en el commit `6651adb`: GitHub Actions (Windows Server 2025, Python 3.13) terminó con `161 passed, 2 skipped` en 11,04 s. También verificó `INICIAR.bat` desde una carpeta con espacios y acentos, que el servidor responde y que una segunda apertura no lanza otra instancia. Los commits posteriores de esta rama solo cambian documentación, así que el código y las pruebas actuales están cubiertos por esa ejecución.

### Cuellos de botella visuales que siguen pendientes

- `TableReader.read()` ejecuta `TextReader.find(img)` sobre toda la imagen en cada captura que cambia, incluso cuando hay un perfil de mesa. El detector de texto vuelve a procesar la imagen; la caché evita parte del reconocimiento repetido de líneas, pero no evita esa detección global.
- Si no existe un perfil completo, `CardReader.scan(img)` busca cartas por toda la imagen usando varias escalas. Con perfil, las cartas se leen en regiones concretas y pueden aprovechar la caché.
- `Profile.from_view()` existe y `Service` carga `%APPDATA%\\Farol\\mesa.json`, pero falta un flujo claro en la interfaz para revisar, confirmar y guardar una calibración válida. No se debe auto guardar una lectura dudosa como perfil.
- El usuario ya recorta la zona de la mesa; falta validar las regiones con capturas reales de la aplicación privada. Sin ellas no es correcto ajustar el reconocimiento ni declarar que la calibración está terminada.

### Próximos pasos de validación

1. Ejecutar y completar la CI de Windows sobre la rama de corrección.
2. Probar capturas de la aplicación privada, con nombres ocultos si se desea: turno del héroe con botones, cartas comunitarias y apuestas visibles.
3. Medir por separado captura, detección de texto, detección de cartas, reconstrucción de acciones, cálculo y renderizado; registrar mediana y percentil 95.
4. Diseñar una calibración guiada que permita confirmar cada región y guardar el perfil solo después de comprobarlo.
5. Optimizar OCR y detección usando esas regiones confirmadas; comparar precisión contra el lector actual antes de sustituirlo.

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
- `test_pilot.py` contiene pruebas de manos completas y de recomendaciones progresivas; todavía falta ejecutar
  la suite Python/Windows sobre la rama de corrección y resolver cualquier fallo que aparezca.
- La arquitectura de visión ya se ha revisado (`table.py`, `cards.py`, `text.py`, `profile.py`, `screen.py`).
  Falta ejecutar `test_vision_*.py` sobre la rama de corrección y validar el lector con capturas reales; mantener
  `MIN_CONFIDENCE = 0.8` hasta disponer de datos para calibrarlo.
- `Follower.acted()` ya crea una copia de la mano antes de añadir la acción; el aviso antiguo sobre mutar el objeto enviado está resuelto.
- No se ha probado en el Windows real del usuario ni con la aplicación privada de su amigo. La rama ya incluye `.github/workflows/windows.yml`, que hace una comprobación automatizada en Windows, pero eso no sustituye la prueba con su mesa real.

## Decisión sobre la parte en directo

El usuario confirma que la aplicación objetivo es una aplicación privada de escritorio creada por su amigo
para partidas entre amigos; los participantes saben y aceptan que Farol se utilice. La identificación anterior
como mesa SNAP de 888poker, con dinero real y desconocidos, fue un error y no debe usarse como premisa ni como
bloqueo del proyecto.

Objetivo inmediato: probar Farol con esa aplicación privada mediante el lector visual local ya existente
(`screen.py` + `vision/table.py`), porque el amigo no puede integrar el envío ahora. La conexión explícita
`POST /api/mesa` (`docs/conexion.md`) queda como mejora futura si la aplicación puede enviar el estado. No automatizar clics
ni jugar por el usuario: Farol solo recomienda. Mantener el aviso visible para todos (`help_shown: true`) y
enviar únicamente las cartas del héroe. Antes de ajustar la detección, pedir capturas de la aplicación real
(su turno, apuestas y cartas comunitarias) y validarlas. No extrapolar esta configuración a otras salas o
aplicaciones de póker.

Hechos de POKER 2: 1 (todo dentro), 2 (página en el navegador) y 3 (barra de manera de jugar; altibajos por
mano: 25,7 muy seguro, 28,4 seguro, 29,0 estándar, 29,2 atrevido, 31,7 muy atrevido).

## Pendiente, en orden

### POKER 2

1. **All-in grande: la corrección ya está implementada y probada, falta validación más amplia.**  
   `model::Oversize` corrige cómo responden los rivales a subidas fuera del rango entrenado y cómo se
   interpretan esas subidas en sus rangos. La CI de Rust pasó las pruebas
   `does_not_shove_a_hundred_blinds_for_nothing`, `shoving_gets_worse_as_stacks_grow`,
   `calls_a_huge_shove_only_with_the_best` y `giant_bets_after_the_flop`. No volver a tratarlo como un
   defecto sin resolver. Próximo paso: ampliar escenarios y contrastarlos con simulaciones independientes;
   las pruebas actuales no certifican toda la estrategia.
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
Está probando la lectura visual local de esa aplicación privada porque el amigo no puede integrar el envío ahora.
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
