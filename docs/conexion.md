# Conectar tu página de póker con Farol

Para quien programa la página. Farol es un programa que se ejecuta en el ordenador de un jugador y le
aconseja en otra pantalla. Tu página le cuenta la mano; él nunca juega ni te devuelve el consejo.

## Dos condiciones

1. **Todos lo ven.** La mesa enseña a todos los jugadores, todo el rato, que ese jugador juega con ayuda de
   Farol (por ejemplo, «Con ayuda de Farol» junto a su nombre). Solo entonces se manda `help_shown: true`.
2. **Solo sus cartas.** Se mandan las del propio jugador, nunca las de los demás. Lo correcto es que tu servidor
   tampoco se las envíe al navegador.

Está pensado para partidas entre amigos que lo saben y están de acuerdo.

## Qué hay que hacer

En el navegador del jugador que usa Farol, manda la mano entera cada vez que cambie algo:

```js
// `mano` es lo que explica la tabla de abajo.
async function contarAFarol(mano) {
  try {
    const r = await fetch('http://127.0.0.1:8787/api/mesa', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(mano),
    });
    const respuesta = await r.json();
    if (!respuesta.ok) console.warn('Farol:', respuesta.error);
  } catch {
    // Farol no está abierto en este ordenador, o esta página no es la que tiene en sus ajustes.
  }
}
```

Espera a que termine un envío antes de hacer el siguiente, para que no lleguen desordenados. Hazlo solo en el
navegador de quien lo haya activado, no en el de todos.

### Si es un programa de escritorio y no una página

Manda lo mismo por `POST` a `http://127.0.0.1:8787/api/mesa`, desde el ordenador del jugador, y añade tú la
cabecera `Origin`. Vale cualquier dirección inventada, por ejemplo `http://mesa.local`, mientras sea la misma que
el jugador escribe en Farol:

```
POST /api/mesa
Origin: http://mesa.local
Content-Type: application/json
```

## La mano

| Campo | Qué es |
| --- | --- |
| `id` | Número o texto distinto para cada mano |
| `help_shown` | `true` si la mesa enseña a todos que juega con ayuda |
| `players` | Los que reciben cartas, en el orden de la mesa (sentido del reloj): `name` y `stack` |
| `players[].stack` | Fichas **al empezar la mano**, antes de poner las ciegas |
| `players[].cards` | Solo en el jugador que usa Farol: `["As", "Kd"]` |
| `hero` | Puesto del jugador que usa Farol en `players`, empezando por 0 |
| `button` | Puesto de quien reparte |
| `sb`, `bb` | Ciega pequeña y ciega grande |
| `ante` | Opcional: lo que pone cada uno antes de repartir |
| `board` | Cartas del centro que ya se ven: `[]`, 3, 4 o 5 |
| `actions` | Todo lo que se ha hecho en la mano, en orden y sin contar las ciegas |
| `result` | Solo al terminar: fichas que gana o pierde en la mano ese jugador (`-40`, `65`) |

Cartas: valor (`2`-`9`, `T`, `J`, `Q`, `K`, `A`) y palo (`s` picas, `h` corazones, `d` diamantes, `c` tréboles).

Acciones: `f` retirarse, `x` pasar, `c` igualar, `r40` apostar o subir **hasta** 40 en total en esa ronda. No hace
falta decir quién: se deduce del orden.

```json
{
  "id": 1057,
  "help_shown": true,
  "players": [
    { "name": "Ana", "stack": 200 },
    { "name": "Luis", "stack": 200 },
    { "name": "Marta", "stack": 180, "cards": ["As", "Kd"] }
  ],
  "hero": 2,
  "button": 2,
  "sb": 1,
  "bb": 2,
  "board": [],
  "actions": []
}
```

Aquí reparte Marta y le toca a ella. Si sube a 6 y Ana se retira, el siguiente envío es igual con
`"actions": ["r6", "f"]`.

## Probarlo

1. El jugador abre Farol, elige «En la página de un amigo», escribe la dirección de tu página y pulsa «Ya estoy
   sentado».
2. Abre tu página en el mismo ordenador, con Chrome, Edge o Firefox. Puede pedir permiso para conectar con este
   dispositivo: hay que aceptarlo. Safari no deja que una página `https` hable con el ordenador.
3. Si algo no cuadra, el motivo sale en la consola.

Farol solo escucha en su propio ordenador y solo atiende a la dirección escrita en sus ajustes. Si el puerto 8787
está ocupado usa el siguiente libre; la ventana de Farol dice cuál.
