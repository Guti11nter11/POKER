"""En torneo, cuántos quedan y cuántos cobran, para que el motor cuente las fichas en premio.

Sale del recuadro de datos de la app («Mi posición: 48/194», y «Posiciones pagadas: 60» cuando lo enseña).
Los inscritos son el mayor número de jugadores visto en el torneo (durante la inscripción tardía aún sube).
Si la app no dice cuántos cobran, cobra el 10 % de los inscritos: la regla que eligió el usuario.
"""

from __future__ import annotations

import time

#: Sin el recuadro durante este rato (una partida que no es torneo, otra ventana), se juega por fichas.
FORGET_AFTER = 600.0
#: Cuántos cobran si la app no lo dice: el 10 % de los inscritos.
PAID_SHARE = 0.10


class Tournament:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._reset()

    def _reset(self) -> None:
        self.entrants = 0
        self.left: int | None = None
        self.rank: int | None = None
        self.paid_seen: int | None = None
        self._seen_at: float | None = None
        self._bb: float | None = None

    def see(self, standing: dict | None, bb: float | None = None) -> None:
        """Apunta lo leído. Si las ciegas bajan, es otro torneo: se empieza de cero."""
        if bb and self._bb and bb < self._bb:
            self._reset()
        if bb:
            self._bb = bb
        if not standing:
            return
        self.left, self.rank = standing["left"], standing.get("rank")
        self.entrants = max(self.entrants, self.left)
        if standing.get("paid"):
            self.paid_seen = standing["paid"]
        self._seen_at = self._clock()

    def prizes(self) -> dict | None:
        """`{"left": …, "paid": …}` para el motor, o `None` si no se sabe nada reciente del torneo."""
        if self._seen_at is None or self._clock() - self._seen_at > FORGET_AFTER or not self.left:
            return None
        paid = self.paid_seen or max(1, round(PAID_SHARE * self.entrants))
        return {"left": self.left, "paid": paid}
