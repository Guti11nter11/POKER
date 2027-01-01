# Estado del proyecto Farol

## Objetivo confirmado

Farol es un asistente de escritorio para la aplicación privada de póker creada por un amigo del usuario. **Solo recomienda**: el usuario realiza todas las acciones y Farol no automatiza clics ni juega por él. Los participantes conocen y aceptan su uso.

La vía activa es el lector visual local de la aplicación privada (screen.py + vision/table.py), porque el amigo no puede integrar ahora el envío de la mano. La conexión estructurada POST /api/mesa queda disponible como alternativa futura. No se debe extrapolar esta configuración a otras salas o aplicaciones.

La auditoría del código y de las pruebas **no requiere que el usuario suba capturas**. Las capturas solo son necesarias para validar el reconocimiento, la calibración y el rendimiento en la aplicación privada real. Existe un modo local para leer una captura y mostrar el resultado en texto:
INICIAR.bat --leer "C:/ruta/a/mesa.png".
El usuario puede copiar y compartir el JSON que imprime, sin adjuntar la imagen.

## Incidencias comunicadas por el usuario

En la primera prueba visual en Windows comunicó que:
- La lectura visual falla algunas veces.
- El análisis tarda demasiado.
- La recomendación puede aparecer después de que ya haya pulsado una acción.
- No está claro que las regiones estén calibradas para esa mesa.

Estas incidencias siguen siendo relevantes para la validación real; no se deben dar por resueltas solo porque pasen los tests sintéticos.

## Auditoría integral del código y correcciones aplicadas

Trabajo realizado sobre la rama farol/visual-provisional, separada de farol/mejoras-rapidez-interfaz:

### Interfaz y tiempo de recomendación

- La aplicación visual publicaba la primera acción provisional con phase="pensando", pero la interfaz principal y la ventana flotante solo mostraban phase="consejo". Ahora ambas muestran la acción desde la primera estimación y la identifican expresamente como provisional.
- La voz sigue reservada a los resultados que el motor marca como estables. Alcanzar el límite de tiempo no convierte automáticamente una estimación incierta en estable.
- El piloto visual añade 1.000 simulaciones acumulables por llamada y vuelve a comprobar la pantalla después de un tramo cooperativo de 25 ms. No es un plazo duro: una llamada individual de WebAssembly no se puede interrumpir. Las tandas siguen usando el mismo acumulado Tally.
- Se mantienen los controles conservadores: confianza interna mínima de 0,8, dos lecturas consecutivas coherentes, paciencia de hasta 2 segundos ante dudas y el criterio de estabilidad del motor. El 0,8 es una puntuación interna, no una probabilidad real de acierto.
- La vista de captura ya aclara que esa cifra es una «puntuación interna de lectura», no un porcentaje de aciertos medido.
- El selector de pantalla se ha corregido para decir que recorta una zona del monitor; no enumera ni captura una ventana real del sistema operativo.

### Errores encontrados y corregidos

- **Contrato de conexión:** antes bastaba con que una acción empezara por f, x, c o r; así podían colarse textos como "fold" o "foobar" y ser interpretados como una acción distinta. Ahora solo se permiten f, x, c o una subida positiva como r40. También se rechazan resultados no finitos (NaN e infinito). Hay pruebas de entradas válidas e inválidas.
- **Contabilización de all-in multiway:** el cálculo de una recompra miraba si un rival individual tenía suficientes fichas para cubrir el all-in. En un bote con varios rivales más cortos, sus aportaciones conjuntas pueden cubrirlo. Ahora se comprueba la aportación total de los rivales y hay una prueba específica para ese caso.
- **Descripción del programa:** se ha corregido la descripción del paquete y del comando para que diga que Farol recomienda; no que juega por el usuario.

### Motor, estrategia y conexiones

- El motor Rust implementa reglas, evaluación de manos, rangos de rivales, simulación de opciones, aprendizaje de perfiles y cálculo de valor esperado.
- La corrección model::Oversize aborda subidas/all-in fuera de los tamaños vistos durante el entrenamiento. Tiene pruebas específicas para evitar empujar 100 ciegas sin motivo, endurecer las respuestas de los rivales al crecer las pilas y tratar apuestas gigantes postflop. Esto ya no debe figurar como defecto sin resolver, aunque conviene ampliar escenarios.
- La barra «Mi manera de jugar» y el ajuste de riesgo/faroles/manos/perfil de amigos ya están implementados. El motor conserva estadísticas de varianza por opción; no es una tarea pendiente de interfaz.
- La conexión estructurada local limita el acceso a la página indicada, exige help_shown: true y rechaza cartas de otros jugadores. El servidor escucha en localhost. Está probada con la página de demostración, no con la aplicación privada real.
- La lógica de juego no automatiza botones ni clics. La persona decide y actúa.

## Validación automatizada más reciente

Los resultados confirmados en GitHub Actions son:
- **Windows, commit 50a33b8: 170 pruebas aprobadas, 2 omitidas, 0 fallos**, en 10,62 segundos. Incluye la nueva prueba de recompra multiway, el contrato de conexión, las pruebas del piloto y la visión sintética.
- También se comprobó el arranque de INICIAR.bat en Windows Server 2025 desde una carpeta con espacios y acentos; el servidor respondió en localhost y una segunda apertura no creó otra instancia.
- **Rust, commit d61f790: 36 pruebas unitarias y 20 de API aprobadas**. La CI ampliada prueba todos los paquetes del espacio de trabajo y compila en modo release el WebAssembly que usan Python y el navegador.
- Las 2 pruebas omitidas en Windows son auxiliares de Android que el test salta en ese sistema; no son fallos.

Estas pruebas demuestran que los módulos probados se comportan como esperan sus pruebas. No prueban el reconocimiento de la mesa concreta ni garantizan que la estrategia sea ganadora contra personas.

## Riesgos y trabajo que sigue pendiente

### 1. Reconocimiento y calibración visual — prioridad máxima

- TableReader.read() vuelve a ejecutar la detección de texto sobre toda la zona recortada cada vez que cambia la imagen, incluso cuando existe un perfil. La caché evita parte del reconocimiento repetido de líneas, pero no evita la detección global.
- Si no hay un perfil completo, CardReader.scan(img) busca cartas por toda la imagen mediante una pirámide de escalas. Con perfil, puede leer regiones concretas y reutilizar la caché.
- Profile.from_view(), Profile.save/load y la carga de %APPDATA%/Farol/mesa.json existen, pero no se ha encontrado un flujo claro en la interfaz para revisar, confirmar y guardar ese perfil. El indicador learned solo comprueba si el perfil tiene botones guardados.
- Las redes se entrenan y evalúan con escenas y mesas sintéticas; la calibración de cartas usa barajas separadas, lo cual es una buena prueba interna, pero no valida el tema visual, tamaños, animaciones ni rótulos de la aplicación privada.
- Hace falta un proceso guiado para confirmar regiones de cartas, bote, stacks, apuestas, asientos y botones. No se deben inventar coordenadas ni reducir umbrales sin evidencia.

### 2. Cantidades y opciones de apuesta

- El lector OCR intenta interpretar cantidades, nombres y botones, y el seguidor reconstruye acciones, apuestas, ciegas y bote. Una cantidad mal leída puede cambiar el precio de pagar y, por tanto, la recomendación.
- El piloto visual actualmente trata la presencia de botones de apuesta/subida como señal de que se puede elegir un tamaño libre (raises=None). Si la aplicación privada solo permite tamaños prefijados, debe comprobarse que Farol no recomiende una cantidad que no esté disponible. La integración con el selector de cantidades y sus límites aún requiere validación.
- El seguidor puede inferir acciones no vistas y ciegas cuando faltan datos. Usa niveles de duda y se abstiene si la reconstrucción no cuadra, pero hay que medir esto con las apuestas y rótulos reales de esa aplicación.

### 3. Estrategia y experiencia de uso

- Las métricas de rendimiento que aparecen en la documentación proceden de bots simulados, no de jugadores humanos. No son una promesa de ganancias ni una certificación de la estrategia.
- El criterio settled del motor se basa en que solo quede una opción activa o se alcance el máximo de simulaciones. Es un criterio práctico de parada, no una garantía matemática de que la mejor acción sea correcta.
- La interfaz nueva no se ha revisado manualmente en un navegador con distintos tamaños (360, 820 y 1280 px). La CI de Windows arranca el servidor y ejecuta pytest, pero no realiza una inspección visual de la página.
- No se ha medido captura, OCR, detección de cartas, reconstrucción, simulación y renderizado por separado en el PC del usuario.

### 4. Instalación, dependencias y mantenimiento

- README.md e INICIAR.bat existen y el arranque se comprueba en Windows.
- La instalación inicial necesita internet y descarga la versión más reciente de uv; las dependencias Python declaran versiones mínimas y aún no están completamente fijadas con un lock reproducible. Conviene fijar versión y verificar integridad del instalador de uv, y generar un lock de dependencias.
- La CI Rust compila el WebAssembly, pero todavía no compara automáticamente el binario generado con agente/farol/modelos/farol.wasm. El historial muestra que el Wasm se actualizó junto a los cambios relevantes de Rust, pero la comprobación de igualdad reproducible puede mejorarse.

## Encargo «reloj y zonas» (rama farol/reloj-y-zonas)

Objetivo: que el consejo llegue a tiempo aunque la mesa tenga un reloj de cuenta atrás y animaciones.
Turno detectado → consejo provisional en menos de 0,5 s y confirmado en menos de 1,5 s, sin perder precisión.
Hay 9 pasos. Los pasos 6 y 7 necesitan el visto bueno del usuario al diseño antes de programarlos.

- **Paso 1 (hecho): medir.** `agente/farol/timing.py` mide cada fase: captura, comparación, lectura completa,
  cartas y textos en toda la imagen, cartas y textos por región, seguidor, espera de la segunda lectura, cada
  llamada al motor y «turno → consejo provisional / confirmado». También cuenta por minuto las lecturas
  completas, las que se deben solo a cambios fuera de las regiones del perfil, y las simulaciones.
  Se enciende en Ajustes de la partida («Medir tiempos»; ajuste `timing`, apagado por defecto). Se guarda en
  `%APPDATA%\Farol\registro\tiempos.jsonl` y `INICIAR.bat --tiempos` lo resume (media, mediana, p90 y
  máximo). `--leer` añade `tiempos_ms`. Hay 7 pruebas nuevas (179 en total).
  Al revisar el código: la causa 6 existe, pero se debe a la huella que guarda el motor
  (api.rs `think`, que incluye `raises`). En turno ajeno no se pasan tamaños de subida y en turno propio sí.
- **Primera medición en el PC del usuario (13 min, sin perfil):** cada lectura completa tarda 1,1 s de media
  (0,6 s buscando cartas en toda la imagen y 0,5 s buscando textos). Hubo 40 lecturas por minuto: la barra
  verde del tiempo, debajo del nombre de cada jugador, obliga a releer casi siempre. La espera de la segunda
  lectura añade 1,4 s. Cada llamada al motor tarda 33 ms. Solo una vez llegó el consejo provisional
  antes de que el usuario actuara, a los 3,2 s. También dijo que lee mal las fichas y las apuestas de los rivales.
- **Arreglos sueltos:** una caja de texto pegada al borde paraba el piloto (text.py). «KeyError: legal» paraba el
  piloto cuando la pantalla decía «te toca» antes que la mano reconstruida. Ahora avisa y espera.
- **Adelanto del paso 7 (hecho, con permiso del usuario):** se piensa con la primera lectura del turno, sobre una
  copia del seguidor, y se enseña como provisional («pensando»). «consejo» sigue esperando a la segunda lectura
  igual, que es cuando se apunta en el seguidor de verdad. También se corrigió la cuenta de un all-in perdido
  cuando la mano acaba sin ver la acción del héroe (`_earned`).
- **Paso 2 (hecho, automático en lugar de a mano, por petición del usuario):** `farol/calibration.py`. Cada
  lectura buena (seguridad ≥ 0,8, dos cartas propias, rivales a la vista) propone un perfil con
  `Profile.from_view` y se junta con el anterior (`Profile.merge`). Cuando no falta nada (`Profile.missing`),
  la página enseña la captura con las cajas. Con «Está bien» se guarda en mesa.json, ya confirmado; con
  «Volver a aprender» se empieza de cero. Solo se lee con un perfil confirmado. El formato pasa a la
  versión 2 y añade `ignore` (zonas a ignorar), `confirmed` y `version`. Un mesa.json antiguo se carga
  entero y queda confirmado.
  Las zonas a ignorar no se pueden detectar bien antes del paso 3: una barra que se encoge cambia cada
  píxel una sola vez. El paso 3 las aprenderá así: si una región cambia pero su lectura sale igual, esos
  píxeles se marcan como ruido.
- **Prueba del paso 2 en la mesa real (usuario):** la calibración se completó y «en gran parte estaba bien».
  Va algo más rápido, pero todavía no lo suficiente. La barra del tiempo no salió en rojo, como era de esperar
  hasta el paso 3. Problemas que contó:
  - Las apuestas se ven como una ficha pequeña con un número al lado («2», «16») entre el asiento y el
    bote. Otras veces salen como fichas de colores con «6 c» o «2 c». Las pilas están en euros con coma
    («12,02», «3,34») y el bote pone «Bote 102,36».
  - Farol dijo que alguien tenía 16 puestas cuando eran 2: se asignan mal las apuestas a cada asiento, o se
    leen mal.
  - Una vez salió «Lo que se ve no cuadra con ninguna forma de jugar la mano» (seguidor), probablemente por
    las apuestas mal leídas.
  - Unidades: según el usuario, no son céntimos. A veces la apuesta lleva «c» y a veces solo un número, según
    cuántas fichas haya. El lector tiene que aceptar las dos formas («16», «6 c») como la misma cantidad.
- **Segunda medición (47 min acumulados, mezcla la versión anterior y la calibrada: el archivo no se vacía):**
  - Las lecturas completas siguen tardando 1,15 s, y en las 787 se buscan cartas (0,62 s) y textos
    (0,51 s) en toda la imagen, incluso con la mesa calibrada. Con perfil, `known` exige zona de cartas
    en todos los asientos, y el texto global se busca siempre. **El paso 4 es lo que más tiempo quita.**
  - En 47 turnos solo hubo 4 consejos provisionales (mediana 3,2 s; p90 9,2 s) y 3 confirmados (mediana 5,8 s).
    La causa probable: el seguidor da duda (≥ 1) o «no cuadra» por las apuestas mal leídas. Entonces se espera
    la paciencia (2 s) y cada espera es otra lectura completa de 1,1 s. **Leer bien las apuestas, y saber de
    quién es cada una, es tan importante como la velocidad.**
  - Hacen falta una forma de vaciar los tiempos antes de medir (por ejemplo `INICIAR.bat --tiempos borrar`) y un
    contador de turnos sin consejo, con su motivo (duda, no cuadra, lectura insegura).
- **Mesa del usuario (mesa.json, leído en su PC):** 5 rivales con nombre, fichas, apuesta y cartas; sitio
  del repartidor solo para el héroe. Por eso se buscaban cartas en toda la imagen en cada lectura: `_dealer`
  miraba toda la imagen siempre que el botón no estuviera en un sitio aprendido.
- **Pasos 3 y 4 (hechos, a falta de probarlos en la mesa real):**
  - Con la mesa confirmada y completa (`_Table.regional`) ya no se busca nada en toda la imagen: cada
    región se lee en un recorte con margen a los lados (una cifra que crece, «2» → «16,50», no se corta) y
    vale lo que caiga sobre todo dentro. Los botones se leen solo en su zona. Un recorte idéntico a uno ya
    leído no se vuelve a leer (`TableReader.texts_in`).
  - Repartidor: si no está en un sitio aprendido, se busca en toda la imagen como mucho dos veces por mano y
    nunca en tu turno; donde salga se apunta en mesa.json (`view.learned` → `Service.improve_profile`, solo
    con lecturas seguras). En unas manos todos los asientos tienen su sitio y no se vuelve a buscar.
  - Cartas de quien no tenga sitio: se miran donde las tienen los demás respecto a su placa, y se aprende.
    Apuestas de quien no tenga sitio: se buscan solo alrededor de su placa.
  - Apuestas con sitio fijo: solo cuentan cantidades solas, y se leen tres veces (normal, con más margen y
    estirada). Gana la mayoría; si las tres salen distintas se avisa y baja la confianza (mejor «duda» que
    una apuesta equivocada). «16» y «6 c» se leen como 16 y 6.
  - Paso 3 (`vision/watch.py`): con perfil, el piloto solo compara sus regiones sin las zonas a ignorar; si
    no cambian, no relee. Lo que cambia en el nombre o las fichas de alguien sin cambiar lo leído allí, fuera
    de la franja de la letra, a la segunda vez se toma por ruido y se guarda en `ignore` (sale en rojo en la
    captura con cajas).
  - Como ahora no se relee si nada cambia, el consejo se confirma cuando la misma lectura dura 0,3 s
    (`STEADY`) en vez de esperar una segunda lectura completa.
  - Medición: `INICIAR.bat --tiempos borrar` empieza de cero; el resumen cuenta tus turnos y los que
    acabaron sin consejo confirmado, con el motivo (lectura insegura, dudas, no cuadra, no se entiende,
    aún pensando). «lecturas_fuera» pasa a ser «lecturas_evitadas».
  - Prueba con una mesa dibujada con la misma disposición y los modelos de verdad: una lectura en la que
    cambian las fichas y la apuesta de un rival tarda 44 ms con la mesa confirmada y 165 ms sin ella (aquí;
    en el PC del usuario la lectura completa tardaba 1,15 s). 202 pruebas.
  - Sin capturas reales no se ha podido ver por qué salió «16» en vez de «2». Si se repite con esta versión,
    lo que más ayuda es `INICIAR.bat --leer captura.png` de ese momento.
- **Tercera medición (31-dic, otro PC del usuario, 10 min, con esta versión):** la mesa NO llegó a
  calibrarse («Falta ver: el nombre o las fichas del rival 5»), así que los pasos 3 y 4 no se activaron:
  1067 lecturas completas (167 ms de media: 77 cartas + 85 textos en toda la imagen), 105 por minuto,
  0 evitadas. Consejo provisional a los 3,9 s de media (mediana 2,5 s). De 31 turnos, 22 sin consejo
  confirmado: 14 «no se entendía la mano», 7 «no cuadra», 1 dudas. Llamada al motor 19 ms.
  - El usuario dice ahora que hay céntimos y euros mezclados («así lo diseñó mi amigo»). Si las apuestas y el
    bote van en céntimos y las fichas en euros, el seguidor lo mezcla todo: probable causa de «no se
    entendía la mano» y «no cuadra». Pregunta hecha al usuario: qué unidad es cada número.
  - También dice que en una resubida tardó mucho en darse cuenta y que «el capital» (fichas) a veces falla.
- **Decidido con el usuario (31-dic):** la app del amigo puede enseñar las cantidades como «puntos» (un
  solo número) o como «céntimos y €». En Farol habrá un ajuste que elige el usuario: «Fichas (puntos)» o
  «Céntimos y euros». Él probará primero en puntos. Mientras aprende la mesa no hay botón para empezar de
  cero (solo sale con la captura final): cerrar y abrir Farol lo reinicia; conviene añadir el botón.
- **Siguiente pieza (POKER 3):** 1) que la calibración no se quede atascada en un rival sin nombre o
  fichas (un asiento que nunca se ve entero no debe impedir confirmar; ver `Profile.missing` y
  `_same_seat`, que no empareja asientos sin nombre ni fichas); 2) unidades: pasar todo a la misma
  (céntimos «c», euros «€» o con coma) según la respuesta del usuario; 3) volver a medir. Después: paso 5
  (candado del historial), 6 y 8–9.
- **Cuarta medición (31-dic, 35 min, versión POKER 3, en puntos):** 48 turnos, 33 sin consejo confirmado:
  23 «no se entendía la mano», 8 «no cuadra», 1 dudas, 1 lectura insegura. Consejo provisional mediana
  2,4 s (p90 5,5 s). Aún 1248 búsquedas de cartas en toda la imagen (81 ms): parte del tiempo sin mesa
  calibrada o sin lectura regional. 2146 lecturas de región, 12 capturas por minuto evitadas.
  - El usuario: «muchas veces no sabe a quién le toca o se vuelve un poco loco». Captura: «Es tu turno pero
    no veo a ningún rival con cartas» (follower.py:334, `Unsure`) con sus cartas J♣ 6♣, «Tú 256» y una
    apuesta «☀ 12» arriba. La confianza que enseña la página sale casi siempre 99 %: solo mide cartas
    propias, comunes y botones, no si se ven las cartas de los rivales ni el seguidor. Engaña al usuario.
  - **Siguiente pieza (POKER 4):** 1) por qué no se ven las cartas de los rivales (`in_hand`): mirar
    `_guess_cards`/`_said_out` en table.py y si en esta app los rivales enseñan dorsos; si un rival tiene
    apuesta o fichas que cambian, tratarlo como que sigue en la mano en vez de parar; 2) que la confianza
    que se enseña baje cuando el seguidor duda o no ve rivales; 3) volver a medir. Pedir al usuario una
    captura entera de ese momento y `INICIAR.bat --leer captura.png`.
  - El usuario manda capturas por partes (en `docs/capturas/`). Corrección del usuario: `rival_con_dorsos.png`
    («Gutinter12», 496, dorsos azules medio tapados por la placa) es **su propia placa**, no la de un rival.
    `rival_sin_cartas.png` es un rival («Gabipapik», 472): placa oscura, nombre en blanco, fichas en
    amarillo, barra verde debajo y **ninguna carta encima**. Corrección del usuario: **la barra verde
    debajo de la placa sale solo en quien tiene el turno** (las dos capturas son de momentos distintos).
    `rival_allin.png`: «David63P» con fichas «0» (all-in), sin barra verde, una pila de fichas de colores
    con «456» a su izquierda (su apuesta) y un círculo naranja con «33» entre la pila y la placa.
    `mi_placa_turno.png`: su placa («Gutinter12», 436) con sus cartas boca arriba encima (K♥ 10♠, medio
    tapadas), barra verde (su turno) y un círculo naranja con «14» en la esquina de arriba a la derecha.
    **El círculo naranja con número hay que ignorarlo siempre** (el usuario no sabe qué es; cada jugador
    tiene uno y cambia durante la partida). Puede que se lea como apuesta o fichas: posible causa del «16»
    en vez de «2».
    `rival_retirado.png` (así queda quien se retira): encima de la placa se ve **su avatar entero** (un
    dibujo en un círculo), fichas «1.184» (punto de miles) y su círculo naranja («50»). Sin barra verde.
    `rival_en_mano.png`: quien sigue en la mano tiene **dos cartas claras boca abajo** encima de la placa.
    El bote sale como «Pozo total: 92» (ya se entendía).
  - **Hecho con esas capturas** (`_look_at_plate`, `without_orange`, table.py; 6 pruebas en
    `tests/test_plates.py` con las capturas reales, 214 en total):
    - Sigue en la mano si encima de la placa hay píxeles claros grises (> 30 %); retirado si casi no hay
      (< 8 %, se ve el avatar). All-in (fichas 0) o con apuesta delante: siempre en la mano.
    - `Seat.acting`: barra verde debajo de la placa = le toca. **Aún no lo usa el seguidor**: siguiente
      paso, para saber de quién es el turno y no esperar a adivinarlo.
    - El número de 1–2 cifras del círculo naranja (y el «0» amarillo del mismo tipo) se quita de los textos
      antes de leer fichas o apuestas.
  - Cierre de golpe (piloto): `BrainError: faltan cartas comunes: hay 0 y hacen falta 3` al pensar en
    turno ajeno (`Pilot._ponder`). Arreglado: ahora devuelve `None` y sigue (1 prueba, 215 en total). La
    causa de fondo (el seguidor cree que es el flop sin ver cartas comunes) sigue sin mirar.
  - `rival_no_visto.png` («josemanue71», 216, cartas boca abajo, círculo «0» a la izquierda): el texto se
    lee bien, pero Farol «no sabe que existe». Con la mesa confirmada solo se leen los asientos aprendidos:
    un jugador que se sienta después de calibrar (o un asiento quitado por `PATIENCE`) no se ve nunca.
    Al usuario se le dijo que pulse «Volver a calibrar» con la mesa llena. **Para POKER 4:** buscar placas
    nuevas en toda la imagen como mucho una vez por mano, fuera de tu turno, y añadirlas al perfil.
  - `cartas_fantasma.png` (vista en directo de la página): dos recuadros blancos de carta con «6♠» y «4♠»
    encima de un trozo de tapete vacío junto al borde verde de la mesa. Farol cree ver dos cartas boca
    arriba donde no hay nada (carta mal leída, o zona de cartas mal aprendida para un asiento con
    `_guess_cards`). Pendiente: saber junto a qué asiento está; exigir más seguridad a una carta que cae
    fuera de las zonas de mano, mesa y asientos. `cartas_fantasma_2.png`: el mismo sitio, justo encima de
    una apuesta de fichas «80» en el tapete: probablemente la zona de cartas de uno de los rivales
    inventados (Rival 3 / Rival 4).
  - `farol_mesa_inventada.png` (la mesa que dibuja Farol, no la app): 5 rivales. josemanue7 228 y
    Damianaves 320 (repartidor) parecen reales; **«CASINO» All-in con apuesta 20, «Rival 3» 266 y «Rival 4»
    266 son inventados** según el usuario. Hipótesis: «CASINO» es un rótulo de la app leído como nombre (y
    «All-in» por fichas 0, quizá el círculo antes del filtro); Rival 3 y 4 sin nombre y con las mismas
    fichas = dos asientos del perfil que leen la misma placa (asientos duplicados al juntar lecturas en
    `Profile.merge`) o asientos aprendidos sobre zonas vacías. Pedido al usuario: recalibrar con la mesa
    llena y una captura entera de la app. **Para POKER 4:** no aceptar dos asientos cuyas zonas de fichas
    se solapen; no aceptar como nombre palabras del rótulo de la app; un asiento sin nombre que nunca
    cambia ni tiene cartas, fuera.
  - Capturas de ese momento (`rival_jose.png`, `rival_damian.png`, `mi_placa_cartas.png`): **en la mesa solo
    hay 2 rivales** (josemanue71 y Damianaves) y el usuario (Gutinter12). Farol dibujaba 5: tres de más.
    En las tres el círculo se quita bien y los dos rivales salen «en la mano» (8 pruebas de placas).
  - El usuario arregló él mismo lo de «CASINO». Recalibrar no servía (se vuelve a aprender lo mal leído) y
    no quiere recalibrar. **Hecho (220 pruebas):**
    - `Profile.tidy` (al cargar mesa.json, al confirmar y al aprender): quita asientos sin nombre cuando los
      demás lo tienen y asientos cuyo nombre o fichas caen en el sitio de otro. Arregla el mesa.json que ya
      tiene el usuario sin recalibrar.
    - Al leer (`_known_players`): si los demás tienen nombre, un asiento sin nombre no cuenta.
    - Jugadores nuevos (`_newcomers`): con la mesa confirmada, una vez por mano y fuera de tu turno se buscan
      textos en toda la imagen; una placa nombre + fichas que no esté en ningún sitio aprendido se añade y se
      apunta (`newseat.N.name/stack` → `Service.improve_profile`).
    - Sin perfil, un rival con fichas 0 y sin cartas vistas ya no se descarta si encima tiene cartas boca
      abajo (all-in).
  - **Carpeta de Farol del usuario** (`C:\Users\Usuario\AppData\Roaming\Farol`, acceso de solo lectura
    concedido en POKER 3 con `device_request_folder_access`): **no había mesa.json**. ajustes.json: captura de
    pantalla, región [0.528, 0.214, 0.472, 0.613], puntos. tiempos.jsonl por minuto: lectura regional
    (mesa confirmada) 11:02–11:10 y 11:40–11:43; el resto, lectura global. El usuario pulsaba «Volver a
    calibrar» (se lo aconsejamos), que borra mesa.json, y no volvía a pulsar «Está bien». Con mesa
    confirmada: 7 turnos, 4 sin consejo; sin ella: 18 turnos, 16 sin consejo. En ambos casos el motivo
    principal sigue siendo «no se entendía la mano».
  - **Hecho:** la mesa se guarda sola cuando lleva `SETTLE` (10) lecturas buenas lista
    (`Calibrator.settled` → `Service._learn`). Textos de la página: ya no hace falta volver a calibrar.
  - Capturas nuevas: `cartas_fantasma_3.png` (6♣ fantasma sobre el borde verde, con lectura global: falso
    positivo de `cards.scan`), `rival_allin_apuesta.png` (Hsr14, fichas 0, cartas boca abajo, apuesta 296
    en fichas a su derecha), `farol_una_carta.png` («Solo veo una de tus cartas» con 10♥ 2♥ a la vista),
    `asiento_vacio.png` (hueco de quien se elimina: círculo oscuro con una silla verde; sin nombre, así que
    ya no cuenta como jugador). El usuario dice que no ve bien las apuestas.
  - **Para seguir:** el botón «Guardar captura» de la página guarda la imagen entera que ve Farol en
    `%APPDATA%\Farol\capturas\`, que se puede leer con `device_stage_files`. Pedir al usuario que lo pulse
    cuando haya errores y probar el lector con esas imágenes (cartas fantasma, apuestas, una sola carta).
  - `mesa_entera_final.png` (captura entera, final de mano: el usuario se había retirado, avatar de cebra
    visible; Hsr14 y josemanue71 all-in enseñando A♦8♠ y J♣10♥ arriba; Hsr14 con 52 detrás). Sin perfil,
    Farol tomaba **las cartas de josemanue71 por las del usuario**, la placa de josemanue71 («0») por la
    suya y al usuario («Gutinter12») por un rival con apuesta 100 (el círculo naranja de 3 cifras).
    Arreglado: las cartas propias tienen que estar en la mitad de abajo (`_find_hole`), y el círculo puede
    tener hasta 3 cifras. Prueba con la captura entera (222 pruebas). Insignias «100%» / «0%» de quién
    gana: no se leen como dinero (ya se excluía «%»). El botón «D» de esta mesa no se detecta («No veo
    quién reparte»): pendiente.
  - **Aviso del usuario: los colores cambian según el formato (tema) que elija el amigo.** Las pruebas de
    color de `_look_at_plate` (dorsos gris claro, barra verde) y `without_orange` (cifras naranjas) solo
    valen para el tema actual. Para POKER 4, hacerlas independientes del color: cartas boca abajo = la zona
    encima de la placa se parece entre los rivales que siguen (todos el mismo dorso) y no a la de quien
    se retiró (cada avatar es distinto); turno = franja nueva bajo una sola placa, comparando con las demás
    o con la lectura anterior; círculo = número corto en una caja casi cuadrada junto a la esquina de la
    placa. Pedir capturas enteras («Guardar captura») con otro tema.
  - `calibracion_propuesta.png` (versión anterior a la del guardado solo): la propuesta estaba **mal**,
    aprendida con el fallo de las cartas de un rival tomadas por las propias: cartas propias sobre J♣10♥
    de josemanue71, «tus fichas» en su «0», Gutinter12 como rival con el círculo «100», Hsr14 sin cajas,
    y cajas de carta verdes sueltas (arriba en el centro y sobre las fichas del bote). Al usuario: «Volver
    a aprender» esta vez y bajar la versión nueva.
  - Cierre: `BrainError: la carta As está repetida` en `Pilot._table` (`brain.view`). Arreglado: `_table`
    devuelve `None`, y el seguidor da «duda» si la misma carta sale dos veces (224 pruebas).
    - `_has_bar`: barra sin mirar el color (tira de color vivo sobre carril negro; entera, sin carril).
      Se mira también sin perfil (`_find_players`).
    - Si a un rival le corre la barra, no es tu turno: las casillas «○ RETIRARSE / ○ IGUALAR» de decidir
      por adelantado se tomaban por botones.
    - Apuestas: como mucho a 0,10 del ancho de la imagen de su dueño (antes 0,14). El montón «30» de la
      izquierda (bote ya recogido; pozo total 105 = 30 + 25 + 50) se tomaba por tu apuesta.
    - Sin perfil, cartas sin placa cerca no son un rival si los demás tienen nombre (las de quien tiene
      «Salió de la mesa» encima de la placa).
    - Las cartas boca abajo rojas también salen «en la mano»; el tiburón (retirado), fuera.
  - `tema2_final_mano.png` (final de mano en el torneo: ercasi14 «WINNER» con dorsos, el resto con avatar):
    todo bien salvo el círculo «50» de JOSEMONFOR leído como apuesta (naranja 0,25 en este tema). Umbral
    del círculo: 0,22 para 2–3 cifras y 0,27 para un «0» solo (las fichas de un all-in en amarillo dan
    0,20). Las fichas nunca pasan de 0,14. 228 pruebas.
  - Más capturas del torneo (`tema2_recompra`, `tema2_allin_ganado`, `tema2_flop_*`): recompra entre manos
    («Esperando a que los jugadores realicen la recompra», un jugador a 0 con avatar y barra), tu all-in
    ganado (tus fichas 0, insignia «100%»), jugador nuevo (to_die4), «DESCONECTADO» encima de un avatar,
    flop con la casilla «○ PASAR/RETIRARSE» y tu turno con «MÍN. 33% 50% 66% MÁX.» y «APOSTAR 200».
    Arreglado (232 pruebas, todas las capturas del torneo y de la partida rápida son pruebas):
    - Con 0 fichas solo sigue en la mano quien tiene apuesta delante o cartas (no quien espera recompra).
    - **Dorsos sin mirar el color:** cuando el detector ve las cartas de un rival encima de su placa, se
      guarda una miniatura de esa zona (`TableReader.back_looks`); después, una placa con algo casi igual
      encima (< 0,07) sigue en la mano y una muy distinta (> 0,2, su avatar) está fuera. Dorsos claros del
      tema espacial: como antes, pero «fuera» por falta de claro solo si en esa mesa ya se vieron dorsos
      claros (`light_backs`). Medido: dorso–dorso 0,02–0,06; dorso–avatar 0,26–0,33; avatar–avatar 0,06–0,12
      (por eso no vale comparar placas entre sí).
    - Apuesta de una cifra: hace falta leerla con seguridad > 0,8 (un «9» del dibujo de tu avatar, 0,31).
  - (Hecho en POKER 4, ver abajo.) Pendiente entonces: usar `acting` en el seguidor y el piloto; que la confianza enseñada baje cuando el
    seguidor duda; volver a medir. Conclusión: en esta app los rivales no enseñan dorsos, y Farol los da por fuera de
    la mano («no veo a ningún rival con cartas»). Hay que saber quién sigue por otra vía: nombre y fichas a
    la vista, apuestas, y cómo se ve un rival retirado (pendiente de captura).
  - **Mano entera del torneo, paso a paso (31-dic, para POKER 4):** `agente/tests/capturas/tema2_mano_01.png`
    … `tema2_mano_09.png`, del reparto hasta que gana to_die4, y en `tema2_mano_completa.json` lo que debe
    leerse en cada una (cartas, mesa, pozo, quién sigue, a quién le toca, apuestas, fichas). Trampas
    apuntadas en el JSON: las antes (180) en el centro que no son de nadie, acciones que pasan entre dos
    capturas (hay que deducirlas por las fichas), el rótulo «PASAR», y en la última un «Pozo total»
    desfasado con la mano ya cobrada.
- **POKER 4 (31-dic, el usuario pidió hacerlo todo en el mismo chat; 247 pruebas del programa, 57 del motor):**
  - Lector: la insignia naranja «26» junto a tu avatar ya no es apuesta tuya (`without_orange`: con la caja
    holgada una insignia baja a 0,195; las cantidades amarillas llegan a 0,14; umbral de 2–3 cifras 0,22 → 0,17).
    «1.002» se leía «002»: en la imagen entera la búsqueda deja fuera el «1.» fino (`TextReader._lost_front`
    vuelve a leer un poco más a la izquierda si lo leído empieza por un grupo entero de tres cifras y solo
    acepta «cifras + punto/coma» pegadas delante; no se nota en el tiempo). Las 9 capturas son prueba
    (`test_whole_tournament_hand`).
  - Seguidor: usa la barra del turno (`_turn`): quien la tiene sigue en la mano y se le pasa al motor como
    `to_act`. Si con ella no cuadra (la barra se queda un momento debajo del que acaba de jugar), se prueba
    sin ella con coste 0,5 (más que suponer una retirada, 0,3). Sin tus cartas y con la barra en otro, tu
    sitio pasa a «no se sabe» y el motor deduce si te retiraste (nadie llama a `acted()` al jugar de verdad;
    antes el seguidor se paraba). Con un solo jugador con cartas la mano ha acabado: no se usa el rótulo del
    bote ni las fichas (el ganador ya ha cobrado). Las 9 capturas seguidas reconstruyen la mano exacta,
    incluida la apuesta de 300 del flop que no sale en ninguna (`test_follows_the_whole_tournament_hand`).
  - Motor (`infer.rs`, `past_street`): en una ronda ya cerrada, a quien «no se sabe» si sigue se le hacía
    pagar gratis lo que costaba seguir. Ahora, si sus propias fichas dicen que no lo puso, se retiró. Prueba
    nueva con todos «no se sabe» (como el tema sin dorsos) mirando tras cada acción: 10 fallos de 70 266
    (antes 695; los que quedan son pagar all-in con muy pocas fichas, que se confunde con retirarse dentro del
    2 % de redondeo).
  - Piloto: mientras juegan otros dice «Le toca a X. Esperando tu turno.» o «Te has retirado. Esperando la
    mano siguiente.». La seguridad de la página es ahora la menor entre la lectura y lo bien que se entiende
    la mano (`grasp`, de la duda del seguidor: 100 % hasta 0,35 y 10 % en `MAX_DOUBT`; 30 % si no cuadra o
    no se ve a ningún rival con cartas; 50 % si aún no sabe qué hicieron antes que tú), con el motivo.
  - Compilar el motor a WebAssembly desde la sesión en la nube: `static.rust-lang.org` está bloqueado, así
    que no se puede instalar `rust-std` para wasm32. Se hizo con el código de la biblioteca estándar de GitHub
    (rust-lang/rust en el commit de `rustc -vV` y su submódulo `library/backtrace`), copiado en
    `$(rustc --print sysroot)/lib/rustlib/src/rust/library`, y
    `RUSTC_BOOTSTRAP=1 cargo build --release -p farol-wasm --target wasm32-unknown-unknown -Zbuild-std=std,panic_abort`,
    y después el `wasm-opt` del script. Todas las pruebas pasan con el nuevo `farol.wasm`.
  - En directo (31-dic, 14:00): con la mesa calibrada solo salía tu carta de la derecha (3♦ sin el 8♥, 9♠ sin
    la J♣). La zona aprendida de la izquierda es una tira estrecha (la tapa la otra) y la calibración del
    usuario era de otra mesa o de otra ventana; `improve_profile` no corrige zonas ya guardadas. Calibrando
    con cualquier captura del torneo se leen bien las dos en todas. Arreglo: si solo sale una, se busca en
    toda la imagen la pareja que lleva esa carta (`_other_hole_card`) y se apunta en `problems` que conviene
    recalibrar (`test_hole_zone_that_no_longer_fits`). Se le dijo que pulse «Volver a calibrar».
  - **Falta:** que el usuario juegue con `INICIAR.bat --tiempos` (primero en el torneo, que es donde se ven
    los dorsos) y comparar con la cuarta medición: turnos sin consejo y por qué (sobre todo «no se entendía la
    mano»), y si la seguridad enseñada baja cuando Farol se lía. En la partida rápida los rivales no enseñan
    dorsos: ahí el seguidor depende de la barra y de las fichas.

- **POKER 5 (31-dic, tarde):** quinta medición del usuario (398 min, versión V3): 164 turnos, 112 sin consejo
  confirmado (52 «no se entendía la mano», 25 «no cuadra», 22 dudas, 12 lectura insegura). Capturas en
  `docs/capturas/` (`fichas_miles_*`, `salio_de_la_mesa*`, `posiciones_*`). Tres fallos de la mesa calibrada,
  arreglados (250 pruebas):
  - **Orden de los asientos:** con perfil, `view.seats` iba en el orden del perfil (los que se sientan después
    al final), no en el del turno. Ahora `_clockwise` desde tus fichas, con el centro en las comunes.
  - **Fichas:** la zona de fichas pilla también el nombre y `_first_amount` cogía «Fermin05» → 5 y «Anemona69»
    → 69. Ahora primero lo que es solo una cantidad, y nunca un texto con pinta de nombre.
  - **Nombres:** la zona del nombre (leída con margen) cogía la parte de arriba de las fichas («dejota101101
    69», «RMVie 15») o el «10 %» de quién va ganando. `_name_words` quita cantidades que no van a la altura
    del centro de la zona.
  - **«SALIÓ DE LA MESA»:** ya no vale como nombre (`_NOT_NAMES`, también «casino»). Una zona aprendida sobre
    el cartel no es un asiento, y el jugador de la placa de debajo queda fuera de la mano (`_AWAY`).
    Prueba con la captura limpia `tests/capturas/tema2_salio_mesa.png` y el perfil desordenado.
  - **Falta:** volver a medir con «Volver a calibrar» y la mesa llena; mirar si «no se entendía la mano» baja.
    Sin probar: un jugador que sale de la mesa con el cartel fuera de toda zona (Fermin05) sigue «en la mano»
    si no hay dorsos que lo digan.

- **POKER 6 (31-dic, 17:30):** sexta medición (V4; `tiempos.jsonl` se acumula: 435 min en total, 37 más que la
  quinta): 48 turnos nuevos, 41 sin consejo confirmado (25 «no se entendía la mano»). En la página salían
  Fermin05 con 11/13/14 (el «7/11» de «Mi posición»), apuestas de 7 y 11, «Tú 12» y nombres con restos de las
  fichas. Con tres capturas del torneo (`tests/capturas/tema2_datos_torneo_*.png`, recortadas de las del
  usuario) y un perfil aprendido de ellas se reproducía casi todo con a0575f1. Arreglado (252 pruebas):
  - **Recuadro de datos del torneo** (`without_panel`, `_PANEL`): con dos rótulos («Nivel actual», «Mi
    posición»…) en una lectura entera se quita el recuadro hasta sus cifras y se recuerda para las zonas.
  - **Tus fichas con perfil** (`_stack_in`, también para rivales): de «GutinterT2» salía 2. Ahora primero lo
    que es solo cantidad, la más cerca del centro de la zona, y nunca algo con pinta de nombre.
  - **Nombre de un solo renglón** (`_name_words`): «chimy36 1O.oE4», «Anemona69 E 880», «X0 chimy36».
  - **«SALIÓDELAMESA» sin espacios** ya es el cartel (`_AWAY` y `_NOT_NAMES`).
  - **Círculo del nivel no es apuesta** (`_badge`): en estas capturas el dorado no llega al umbral de
    `without_orange` y salían apuestas de 23, 25, 48, 53 y 62; por eso el perfil aprendía la zona de la
    apuesta encima del círculo y no veía la de 2.200 de Gafitasmith. Un número de hasta 3 cifras en una
    esquina de arriba de la placa no es apuesta.
  - **Falta:** que el usuario pulse «Volver a calibrar» (su mesa.json tiene zonas aprendidas con esos fallos),
    borre o renombre `tiempos.jsonl` y vuelva a medir. Sin tocar: «Carta alta: Rey» tapando tus fichas.

## Correcciones posteriores — 1 de enero de 2027

Trabajo realizado sobre `farol/reloj-y-zonas` tras revisar una captura de la mesa real. La captura privada no se ha añadido al repositorio para no publicar nombres de jugadores.

### Avisos «Salió de la mesa»

- Se añade `Seat.left_table`, independiente de `Seat.in_hand`: abandonar la mesa no se confunde con foldear la mano actual.
- `_is_away` reconoce «Salió de la mesa» con o sin espacios; el texto no se acepta como nombre.
- `_mark_away_seats` relaciona el aviso con la placa situada debajo usando solapamiento horizontal y distancia vertical. Los avisos duplicados se asignan al mismo asiento y no crean jugadores.
- En perfiles se añade la región opcional `SeatRegions.away`. Para perfiles antiguos se deriva de la región del nombre y se vigila como región de estado. El formato de `mesa.json` pasa a versión 3 y sigue aceptando perfiles anteriores.
- La salida se aplica al abrir la mano siguiente. Si todavía hay cartas en el asiento, se conserva en la mano actual; no se fuerza `in_hand=False`.

### Elementos de interfaz y límite de jugadores

- «Casino» y variantes OCR frecuentes (`caslno`, `cas1no`) se excluyen como nombres. En perfiles antiguos, una región de nombre que contiene exclusivamente esa etiqueta se descarta.
- Se crea `farol/limits.py` con `MAX_PLAYERS = 10`, alineado con `farol-core::game::MAXP`. El seguidor visual y el contrato de conexión utilizan el mismo límite: diez participantes en total, incluido el héroe.
- Al iniciar una mano, el seguidor no cuenta como participante nuevo a un asiento marcado `left_table`, salvo que aún tenga cartas en la mano actual.

### Pruebas y estado de validación

- Pruebas nuevas para carteles con y sin espacios, avisos duplicados, exclusión de Casino, perfiles antiguos, diez jugadores, once jugadores, salida antes de la mano siguiente y salida durante una mano ya iniciada.
- **GitHub Actions — Windows, commit `dd0fc12c94c310d9b2c2dffb0c209f4c60743931`: 264 pruebas aprobadas, 2 omitidas, 0 fallos.** También pasan la instalación en una carpeta con espacios y acentos y el arranque doble.
- Esta validación cubre las pruebas automatizadas y las capturas guardadas en el repositorio. La calibración y la lectura de la aplicación privada todavía deben comprobarse en una sesión real; no se promete que una lectura OCR nunca pueda fallar.

### Revisión de la misma captura (1 de enero, tarde)

- **Lo que enseñaba de verdad la captura:** los textos blancos grandes son los rivales que Farol creía ver
  (`pilot._boxes`). Había 9: dos falsos («CASINO» y «SALIÓ DELAMESA», este con su recuadro sobre el cartel de
  jelizondoh), más «KRISUNO 15028» y «Fernili8 704» con restos de las fichas. Con el héroe eran 10: por eso
  saltaba el límite de 9. **Subir el límite a 10 no lo arreglaba**: dejaba pasar a dos rivales inventados.
- Reproducido con la captura limpiada a mano (sin los rótulos de Farol; no se guarda en el repositorio por
  los nombres) y un perfil con zonas malas. El código de la mañana ya quitaba el cartel entero y «CASINO», pero
  **un trozo del cartel** («SALIÓ DELAMES», «DELAMESA», «1 SALIÓ DELAMES») seguía saliendo como jugador.
- Arreglado (291 pruebas):
  - `_is_away` reconoce trozos del cartel y letras mal leídas; `_is_ui_label`, «CASIN0», «GASINO» y
    «Levantarse» (el desplegable de levantarse de la mesa).
  - `_one_per_place`: dos asientos uno encima de otro y casi pegados son el mismo; se queda la placa con
    nombre y fichas y hereda el aviso. Vale con perfil y sin perfil, y para los que se sientan después.
  - El aviso leído en la zona de un nombre se da al jugador de la placa de debajo (`_mark_away_seats`); antes
    podía quedarse en el asiento falso.
  - `_clean_name` quita cifras sueltas detrás del nombre; `_join_pieces` une «LAP» + «4A».
  - `_badge` con perfil: la apuesta de 75 de KRISUNO, a la altura del nombre y junto al círculo de nivel, se
    tiraba como si fuera el círculo. Ahora el círculo tiene que ir más arriba que el nombre.
  - Prueba real: `tema2_salio_mesa.png` con la zona sobre el cartel entero y sobre cada mitad.
- **Sin arreglar (es OCR, no lógica):** en capturas pequeñas «Francisc177» sale «Francisc17» (el círculo tapa
  el último 7) y «MASA02222» a veces «MASA02223». Con la mesa aprendida se leen mejor.
- **Falta (usuario):** probar en la mesa del amigo; si vuelve a salir un rival de más, pulsar «Guardar captura»
  en ese momento y pasar la imagen.

### Turno sin consejo y fichas mal leídas (1 de enero, 15:45)

- **Capturas del usuario:** en su turno (7♦5♠, 100/200, subida a 500) la página decía «Lo que veo en la mesa no
  cuadra» sin más, y enseñaba ciegas, fichas y bote inventados. La lectura sin perfil de la app limpia era casi
  buena; lo que fallaba:
  - **La apuesta de 200 de la ciega grande** (encima y a la derecha de la placa, junto al círculo de nivel) se
    tiraba como si fuera el círculo. Sin ella el seguidor deducía 50/100, un rival «igualando 500 con 395» y bote
    1.100. `_badge`: el círculo es del tamaño de sus cifras (`side <= 1.5 * min(w, h)`).
  - **Antes tras una subida:** el «Pozo total» lleva dentro lo apostado; lo que sobra (120) son antes. Ahora es
    otra opción (coste 0,3) y gana la que explica el bote; puede ser también la apuesta de alguien que se
    retiró, por eso no se da por hecho. Las fichas de salida llevan dentro los antes (`_paid`): salían 30 menos.
  - **Fichas de Pavita1955 (mano A-Q):** leídas con dudas («4.577:»), su placa se emparejaba con el «50» del
    círculo, que va encima del nombre. Las fichas van siempre debajo del nombre, y si solo se leen con dudas
    se usan como último recurso.
  - Resultado con la captura del turno: 100/200, ante 30, bote 920, las fichas de la pantalla, duda 0,5.
- **Avisos:** la página y la ventanita dicen siempre «TE TOCA · igualar cuesta X» (y «sin consejo» si no lo hay),
  con sonido al empezar el turno; si no entiende la mano: «En esta jugada no te fíes de Farol: decide tú».
  Mientras comprueba otra lectura ya no pone «Esperando tu turno».
- **Seguro:** «Volver a calibrar» guarda la mesa anterior en `mesa.anterior.json` en vez de borrarla.
- 295 pruebas. Las capturas del usuario no se guardan en el repositorio (nombres reales); las pruebas nuevas usan
  los mismos números con nombres inventados.
- **Lista del amigo (opinión):** lo que de verdad falla es la lectura de cantidades y el seguimiento de la mano;
  cada fallo arreglado hoy salió de una captura real, no de una lista. Diez asientos, jugadores que se van,
  perfiles antiguos y pruebas de regresión ya estaban. El rendimiento va después: primero que acierte.
- **Falta (usuario):** jugar con esta versión y pulsar «Guardar captura» cada vez que diga «no cuadra» o lea
  mal unas fichas; con esas imágenes se arregla lo siguiente. Pendiente: botón para volver a la mesa anterior.

### Revisión independiente (1 de enero, tarde)

Un revisor aparte (pedido por el usuario) repasó todo lo de hoy contra las capturas del repositorio y las del
usuario. Confirmó que los cambios de lectura solo arreglan cosas (también to_die4 300, ívanadrian82 50 y los
asientos repetidos de `salio_de_la_mesa_2`). Arreglado de lo que encontró (314 pruebas):
- Los filtros del cartel y de «CASINO» eran demasiado flojos: «Saliou», «Odelia», «Casini», «Casimo»… dejaban de
  ser nombres. Ahora un trozo del cartel de menos de 8 letras tiene que casar tal cual, y «CASINO» solo admite la
  primera letra cambiada o las lecturas vistas («CASIND»).
- Fichas no vistas al abrir la mano: se suponían y nunca se corregían (`guessed` no se marcaba).
- «Mi posición 89/148» del torneo salía como ciegas seguras (`read_blinds`): `tema2_mi_turno` acababa en «no
  cuadra». Un «a/b» suelto ya solo vale si antes del flop alguien puso justo esa ciega.
- «TE TOCA» seguía puesto sin captura («ciego»); y tras el primer pitido no volvía a sonar si Farol se rendía.
- `_notice_dealer` no movía el ante de la ciega grande; `_join_pieces` pegaba «Fold»/«SB»; `_clean_name` cortaba
  «Rival 3».
- Seguros nuevos: si las fichas de la pantalla no cuadran con la mano entendida, aviso y +0,5 de duda
  (`_stacks_apart`); aviso cuando se suponen antes tras una subida (y como mucho ¼ de ciega grande por
  jugador); aviso de fichas leídas con dudas (`unsure_stacks`).
- Botón «Volver a la mesa anterior» (`Service.restore_profile`, orden `calibrar_anterior`); intercambia las dos
  mesas, así que se puede deshacer.
- Sin hacer: una `FakeApp` con antes para jugar manos enteras con ellos.

### Farol se paraba en la partida (1 de enero, 16:55)

- El usuario probó la versión nueva y el piloto se paró con `StopIteration` en `_regional_dealer`: con la mesa
  aprendida, repartía alguien que se sentó después de calibrar (`_newcomers`, con `SeatRegions()` que no está en el
  perfil) y se buscaba su sitio en el perfil con `next` sin valor por defecto. Igual en `_guess_cards`. Ahora
  `_profile_index` devuelve `None` y no se apunta nada para el perfil.
- **Red de seguridad:** `Pilot.run` salta cualquier fallo inesperado (hasta `MAX_FAILURES` = 20 seguidos): lo
  dice en la página (fase «fallo», con pitido doble y sin «TE TOCA»), guarda la imagen en
  `capturas/fallo-*.png` (la primera de cada racha) y el detalle en `registro/errores.txt`, y sigue mirando.
- 317 pruebas.

### La mesa aprendida no valía en otra mesa (1 de enero, 17:05)

- Capturas del usuario en otra mesa del torneo (8 sitios, rivales en otras posiciones): la página veía a un solo
  rival (jpa_palma) de seis, el repartidor en el héroe, el bote (696) como apuesta del héroe y «TE TOCA» cuando
  eran las casillas de decidir por adelantado («○ RETIRARSE ○ IGUALAR», sin cantidad) y le tocaba a jpa_palma.
  Sin perfil, las dos capturas se leen bien (bote 176/696, apuestas 40/80, luizJ reparte, no te toca): el fallo
  era la mesa aprendida en la mesa anterior.
- **Seguro nuevo (`_WithProfile._check_fit` + `profile_fits`):** una vez por mano (al ver tus cartas nuevas) se lee
  también la pantalla entera y se compara con lo leído por zonas: jugadores que faltan, fichas, apuestas, bote y
  «te toca» (vale doble). Con dos diferencias o más, `Service.table_changed`: guarda la mesa como anterior, avisa
  en la página y la vuelve a aprender sola; esa lectura ya sale de la pantalla entera. Probado: con la mesa
  aprendida de `tema2_mano_01` siguen valiendo las 13 capturas de esa mesa; con la aprendida en la mesa del turno,
  la captura nueva se detecta como otra mesa.
- Coste: una lectura entera más por mano.
- Sin hacer: reconocer el circulito de las casillas de decidir por adelantado (ahora solo lo evita la barra del
  turno del rival).
- 318 pruebas.

### Mano que ya no se entiende (1 de enero, 17:17)

- Captura tras retirarse el usuario (river Q♥3♥K♦5♦6♦, bote 3.236): la lectura sin perfil sale perfecta (6
  rivales, fichas, bote, Ser77 con cartas), pero la página dibujaba una mano vieja: bote 300, fichas de antes, un
  rival «G3d» con las fichas del héroe (3.962) y «HenrickAbr 120». El seguidor no podía explicar la mesa y la
  página seguía enseñando la última mano reconstruida.
- Arreglado: si el seguidor no entiende la mano (`Unsure`), no se dibuja la de antes; se enseña el aviso.
- **Sin resolver:** de dónde sale «G3d». Hipótesis: con el héroe sin cartas (retirado), su placa se toma por un
  rival (`_own_plate` se guía por las cartas propias). Hace falta la captura de ese momento («Guardar captura»).
- Pendiente también: la ficha «D» junto a Ser77 no se detecta («No veo quién reparte»).

### «No cuadra» en la mano siguiente (1 de enero, 17:21)

- Turno del usuario (5♥4♠, 75/150, ante 20, bote 385): la lectura era buena, pero el seguidor arrastraba cosas
  de manos anteriores. Con las ciegas viejas (100/200, de otro torneo) primero y la manera de contar el bote mal
  aprendida, la duda subía a 3,75 y, con cualquier otra cosa, «no cuadra».
- Arreglado: si se ven justo la pequeña y la grande (una el doble de la otra), mandan sobre las de la mano
  anterior (`blinds_from_bets`); la manera de contar el bote se aprende por mayoría (`_pot_votes`) y la otra
  sigue valiendo con coste 0,05 (`_pot_error`). Duda 0,01–0,21 en todos los casos.

### Nombre gris que no se lee y botón «MÁX.» cortado (1 de enero, 17:25)

- Turno del usuario (A♦3♣, 75/150, ante 20, bote 815): faltaba CAMALEON838 (su nombre gris no salía en la lectura
  entera) y con él su ciega de 150, y salía un rival «MÁ 450» (el botón «MÁX.» cortado en el borde y el 450 del
  recuadro de la apuesta). El bote no cuadraba.
- `_rescue_names`: a unas fichas sin nombre se les mira justo el renglón de encima, de cerca (dos recortes; unos
  65 ms). «min», «max», «ma», «mi» ya no son nombres. Ahora: 7 jugadores, bote 815, ante 20, duda 0,55.
- 321 pruebas.

### Últimas capturas con la versión vieja (1 de enero, 17:35)

- El usuario avisa de que **no había actualizado**: todas las capturas desde las 16:55 eran de la versión de la
  mañana. Con la versión actual se leen bien. Aun así, de ellas salen tres arreglos más (324 pruebas):
  - `_rescue_names` mira primero las fichas más grandes: con cuatro apuestas sueltas delante, no llegaba a las
    de CAMALEON838 (11.340) y su apuesta de 250 se le daba a PUNTEROYFLAN.
  - Fichas cortadas en el borde de la zona capturada («4.90» salía 4,9): no se dan por buenas y se avisa de
    ampliar la zona.
  - `Pilot._drawn_pot_off`: si el bote de la mano entendida no es el de la pantalla, no se dibuja la mano.
- **Siguiente chat:** que el usuario pruebe la versión actual; si algo falla, pedirle `%APPDATA%\Farol\mesa.json`
  y la captura de «Guardar captura» (o `capturas/fallo-*.png` y `registro/errores.txt`).

### Zona aprendida encima de otra placa (1 de enero, 17:45)

- Ya con la versión nueva: una zona aprendida al lado de la placa de pataflex leía «patame» y salía un rival de
  más; `profile_fits` no lo veía porque solo contaba los que faltaban.
- `_stacked`: dos asientos cuyas cajas se pisan (¼ de la menor) son el mismo; gana el de nombre más largo.
  `profile_fits` cuenta también los jugadores que solo salen por zonas. 325 pruebas; las 13 capturas de una misma
  mesa siguen valiendo.
- Pendiente: la ficha «D» amarilla de esta mesa no se detecta («No veo quién reparte»); «jugg17» sale «ugg17» con
  la mesa aprendida (zona del nombre un poco corta por la izquierda).

### Siguiente pieza: estilo de cada rival y fichas en ciegas (1 de enero, 19:10)

- El usuario pide «identificar a cada jugador y su forma de jugar y tomar decisiones con eso», y fijarse en las
  fichas propias y de los demás. **Ya existía:** el motor aprende un perfil por rival al acabar cada mano
  (`Follower` → `learn` → `rivales.json`, casado por nombre con `Rivals.key`) y lo usa al aconsejar; la etiqueta
  sale a partir de 12 manos (`Profile::style` en model.rs). Lo que faltaba era **verlo en la mesa**.
- Hecho (empezado en este chat, subido): `Pilot._known` manda con la mesa el estilo y las manos vistas de cada
  rival (`people`); la página pone debajo de cada rival «agresivo · 23 ciegas» o «5 manos vistas · 23 ciegas», y en
  ti las ciegas que te quedan. 325 pruebas.
- **Para el chat siguiente:** 1) comprobar que se aprende de verdad en la partida real (manos seguidas hasta el
  final; `hands_seen`); 2) que el consejo diga cuándo ha tenido en cuenta el estilo del rival; 3) aviso de pocas
  ciegas (torneo: empujar o retirarse); 4) pendientes anteriores: ficha «D» amarilla, «ugg17», circulito de las
  casillas de decidir por adelantado.

### Hecho: el consejo dice qué sabe de cada rival, y aviso de pocas ciegas (1 de enero, 19:40)

- Motor (`api.rs`, `read_on_rivals`): en vez de «J1: agresivo.», el consejo dice «Tengo en cuenta cómo juega J1
  (visto en 20 manos): suelto y pagador, paga con demasiado, así que no le farolees…», y de los que aún no tienen
  12 manos, «De J1 aún sé poco: lo trato como un jugador normal». En la prueba, contra un pagador aprendido, subir
  con AK rinde 8 ciegas en vez de 3,3: el perfil sí cambia las cuentas.
- Motor (`short_stack`): antes del flop, con 10 ciegas o menos, «Te quedan 8 ciegas. Con tan pocas, ir con todo
  es mejor que subir poco…» (o «…lo normal es ir all-in o retirarse…» si aconseja retirarse). En la mesa, debajo de
  tus cartas, «8 ciegas: todo o nada».
- `Follower.close`: si el motor no acepta una mano para aprender, ya no se pierde en silencio: se apunta en el
  registro y se cuenta en `hands_unlearned`.
- `farol.wasm` recompilado (con el rodeo de la biblioteca estándar de GitHub descrito arriba). 24 pruebas de API en
  Rust (2 nuevas) y 325 de Python.
- **Siguiente chat:** 1) que el usuario pruebe en la partida real si salen estas frases y si «manos vistas» sube
  mano a mano (si no sube, pedir el registro: saldrá «No se ha podido aprender de la mano…»); 2) pendientes
  anteriores: ficha «D» amarilla, «ugg17», circulito de las casillas de decidir por adelantado.

### Ideas de los libros clásicos frente a lo que ya hace Farol (1 de enero, 19:55)

El usuario pasó dos listas de libros (Sklansky, Harrington, Janda, Acevedo, Miller, Tendler…) y pide que Farol
no decida solo por el % de ganar. No se han leído los libros (no están ni se guardan aquí); se comparan sus ideas
más conocidas con el motor:

- **Ya lo hace:** rangos según lo que ha hecho cada rival (`agent.rs`, pensar en rangos y no en manos); simular
  cómo responde cada rival, incluidas las retiradas (valor de farolear, de apostar por valor y lo que se gana en
  calles siguientes, no solo el precio de pagar); plan entrenado jugando contra sí mismo, cerca del juego
  equilibrado; contexto con posición, precio, profundidad de fichas y agresión (`ctx.rs`); ajuste a cada rival
  por su perfil (juego explotador); aviso de pocas ciegas. Ejemplo real de la prueba: con 31 % de ganar y 40 %
  necesario, aconseja apostar fuerte porque se retiran manos mejores.
- **Falta (por orden):**
  1. **Torneo: las fichas no valen lo mismo que el premio (ICM, Harrington/Snyder/«Endgame Poker Strategy»).**
     Farol maximiza fichas. Cerca de cobrar o en la mesa final, perder todo cuesta más de lo que gana doblar.
     Idea: un ajuste «Premios» (cuántos cobran y cuánto, jugadores que quedan) y, con él, pasar a valor de premio
     las jugadas con all-in; sin ese dato, seguir como ahora. **Preguntar al usuario primero** si sus torneos
     tienen premios y cuáles.
  2. **Comprobar el «todo o nada» con pocas ciegas** contra las tablas de empuje conocidas (con 10 ciegas o
     menos): pruebas que lo confirmen en varias posiciones.
  3. **Explicar más motivos** en el consejo: posición («hablas el último»), lo que puede ganarse después (cuando
     paga sin llegar al %) y el valor de que se retiren.
  4. Si la app tiene torneos con recompensa por eliminar (bounties), tenerla en cuenta.
- Después, los pendientes de la mesa: ficha «D» amarilla, «ugg17», circulito de decidir por adelantado.

### Hecho: todo o nada con pocas ciegas y más motivos en el consejo (1 de enero, 22:10)

- El usuario decide: punto 4 (recompensas por eliminar) **no hace falta**; el 1 (premios) espera a que dé los
  datos (cuántos jugadores, cuántos cobran y cuánto, y si se ven en pantalla).
- **Punto 2.** Con 7, 10 y 14 ciegas, en las cinco posiciones, Farol daba subidas «a medias» (subir a 69 con 200)
  y pagar la ciega con K9: sus valores estaban dentro del error de la simulación frente al all-in. Nuevo
  `commit_or_shove` (agent.rs): antes del flop, si lo mejor es subir un tercio o más de tus fichas, o con 10 ciegas
  o menos pagar o subir poco, y todo o nada rinde lo mismo dentro de dos errores, se elige todo o nada. Se respeta
  lo de en medio cuando rinde claramente más (solo pagar con AA: 5,9 frente a 4,6 ciegas).
  Comparado con las tablas de empuje (Nash): la ciega pequeña coincide; en primeras posiciones Farol es algo más
  cerrado (A5 fuera desde el cutoff con 7 ciegas), porque simula rivales que pagan con más manos de lo debido, y
  contra ellos ese empuje pierde 0,2 ciegas. No se ha forzado. Prueba `few_blinds_is_all_or_nothing`.
- **Punto 3.** Nuevos motivos (api.rs): posición («Tienes posición: hablas el último y verás antes qué hace tu
  rival» / «Sin posición…»), y al pagar sin llegar al %: «si ligas, en las rondas siguientes puedes ganar bastante
  más de lo que pagas ahora» (en el river: «tu rival a veces apuesta sin tener nada»). Prueba `says_who_speaks_last`.
- `farol.wasm` recompilado. Rust: 37 + 24 pruebas; Python: 325.
- **Siguiente:** punto 1 (premios), con los datos del usuario; después, los pendientes de la mesa.

### Decidido para los premios del torneo (punto 1) (1 de enero, 22:05)

- El usuario cambia de torneo a menudo: **no habrá datos por torneo**. Regla fija: **cobra el 10 % de los
  inscritos**, con un reparto típico de torneo que crece hacia el primer puesto. La cantidad del bote no
  importa: solo el reparto.
- Su app enseña un recuadro (captura del usuario, 1 de enero): «Nivel actual: 1 (03:55)», «Bote total de
  premios: 100 €», «Inscripción tardía: 58:53», «Mi posición: 18 / 199». De «Mi posición» salen tu puesto y los
  que quedan; los inscritos serán el mayor número visto en ese torneo (durante la inscripción tardía aún sube).
- **Pendiente de respuesta:** si ese recuadro se ve siempre mientras juega o solo al abrir un menú. Si no se ve
  siempre, se escribirán a mano en los ajustes.
- Idea para hacerlo: leer ese recuadro (o los ajustes) → cuántos cobran y cuánto falta para cobrar → con las
  fichas de tu mesa y la media de los demás, un modelo de premios aproximado (con 199 jugadores no se puede el
  cálculo exacto) que vuelva más caras las jugadas con all-in cerca de cobrar y en la mesa final. Lejos de
  cobrar, seguir por fichas, que es casi lo mismo.

### Hecho: premios del torneo (punto 1) (1 de enero, 22:45)

- El recuadro se ve siempre (captura del usuario, ahora en `tests/capturas/tema2_datos_torneo_4.png`: «Mi
  posición: 48 / 194», 7 rivales bien leídos). `read_standing` (vision/table.py) saca del recuadro tu puesto y
  cuántos quedan, y «Posiciones pagadas» cuando sale (en `tema2_mano_01.png` ponía 60 de 197: ese torneo pagaba un
  30 %). Se lee con la lectura de pantalla entera, una por mano; `TableView.standing`.
- `farol/prizes.py` (`Tournament`): inscritos = el mayor número visto; cobran los que diga la app o, si no lo dice,
  el 10 %; ciegas más bajas = otro torneo; sin recuadro en 10 minutos, por fichas. El piloto lo pasa al motor.
- Motor, `prize.rs`: modelo de premios ICM (Malmuth-Harville) con tus fichas frente a la media de tu mesa, lo que
  ganas sale de los demás, y al caer dentro de premios se cobra el puesto. Reparto 1/puesto^0,9. Cada mano
  simulada se cuenta en premio. Riesgo (perder/doblar): 1,06 con 194 y 20 pagados; 1,55 con 30; 1,95 con 22;
  1,0 cara a cara. Ejemplo (prueba `near_the_money_risks_less`): pagar un all-in de 20 ciegas con AK, sí lejos
  de cobrar y no con 22 quedando y 20 cobrando; con QQ, sí. El consejo dice «Quedan 22 y cobran 20: perder tus
  fichas te costaría 2,0 veces lo que ganas doblándolas, así que arriesgo menos en los all-in.».
- Rust: 41 + 25 pruebas; Python: 330. `farol.wasm` recompilado.
- **Siguiente:** que el usuario lo vea en un torneo real cerca de cobrar. Posibles mejoras: en la mesa final,
  usar las fichas reales de todos en vez de la media; enseñar en la página «puesto 48/194 · cobran 20».
  Pendientes de la mesa: ficha «D» amarilla, «ugg17», circulito de decidir por adelantado.

## Prioridades siguientes

1. Probar en la mesa privada que «Salió de la mesa» se asocia siempre al asiento correcto, tanto con perfil antiguo como con perfil recién calibrado.
2. Comprobar que Casino y otros controles de interfaz nunca generan asientos falsos; añadir variaciones de texto si el tema cambia.
3. Medir de nuevo los tiempos con perfil confirmado y revisar las lecturas de apuestas/fichas en la mesa privada.
4. Verificar los tamaños de apuesta disponibles y que las cantidades recomendadas se puedan ejecutar manualmente.
5. Revisar visualmente las cuatro secciones de la página en distintos tamaños.
6. Fijar dependencias/instalador y añadir comparación del artefacto WebAssembly generado.
7. Ampliar pruebas estratégicas independientes para pilas cortas/largas, botes multiway y acciones poco habituales.

## Ramas y decisión de integración

- Rama de desarrollo más avanzada: `farol/reloj-y-zonas` (últimas correcciones: 1 de enero, 15:45).
- Versiones anteriores: `farol/visual-provisional` y `farol/mejoras-rapidez-interfaz`.
- Revisión antigua en borrador: PR #1 (https://github.com/Guti11nter11/POKER/pull/1), con base anterior. No se ha integrado en la rama base.
- La ruta de uso actual es la captura visual local de la aplicación privada. La conexión POST /api/mesa queda como alternativa futura si el amigo puede integrarla.
- Mantener el aviso visible para los participantes y enviar únicamente las cartas del héroe en cualquier futura integración estructurada.
